const $ = (id) => document.getElementById(id);
let selected = null, busy = false, refreshQueued = false, lastDetailVersion = null;
let stream = null, streamTask = null;
let metadataTimer = null, detailEpoch = 0;
let selectedConversation=null, conversationsAvailable=false, conversationEpoch=0, conversationArtifactEpoch=0;
let conversationStream=null, conversationStreamId=null, conversationReconnect=null;
const conversationCache=new Map(), conversationInputs=new Map(), conversationCursors=new Map();
const conversationUpdates=new Map(), conversationDrafts=new Map(), conversationSubmissions=new Map();
const conversationAttempts=new Map(), conversationSnapshots=new Map(), conversationScrolls=new Map(), conversationSending=new Set();
const eventCache = new Map(), cursors = new Map(), drafts = new Map(), contextMetrics = new Map();
const states = {queued:"排队中",running:"研究中",completed:"已完成",partial:"证据有限",failed:"失败",cancelled:"已取消"};
function usageText(task){return "第 "+task.attempts+" 次执行；工具 "+task.usage.tool_calls+" / "+task.request.max_tool_calls+"；模型 "+task.usage.model_requests+" / "+task.request.max_turns+"；已知用量 "+task.usage.total_tokens+" tokens"+(task.usage.unknown_model_requests?"；另有 "+task.usage.unknown_model_requests+" 次请求用量未知":"");}
function setView(research){
  $("new-view").hidden=research;$("conversation").hidden=!(research&&selectedConversation);$("detail").hidden=!research;
  const host=selectedConversation?$("artifact-host"):$("legacy-detail-host");if($("detail").parentNode!==host)host.append($("detail"));
  $("legacy-detail-host").hidden=!!selectedConversation||!research;$("main").dataset.view=research?"research":"new";
}
function element(tag, text, className) {const node=document.createElement(tag);if(text!==undefined)node.textContent=text;if(className)node.className=className;return node;}
function apiErrorMessage(detail) {
  if(typeof detail==="string")return detail;
  if(!Array.isArray(detail))return "请求失败";
  const errors=detail.filter(item=>item&&typeof item==="object");
  if(errors.some(item=>item.type==="extra_forbidden"&&Array.isArray(item.loc)&&item.loc[0]==="body"&&["allow_cloud_knowledge","paper_urls","document_ids","structured_reading","semantic_review","subquestions"].includes(item.loc[1])))return "服务端版本较旧，无法接收当前网页的请求。请重启 OpenThesis，再刷新页面。";
  const messages=errors.map(item=>{
    const field=Array.isArray(item.loc)?item.loc[1]:null;
    if(field==="topic")return item.type==="string_too_long"?"研究问题最多输入 2000 个字符。":"研究问题不能为空，请输入要研究的内容。";
    if(field==="subquestions")return "子问题最多 6 条，每条最多 500 个字符。";
    if(field==="max_papers")return "精读篇数必须为 1–8 之间的整数。";
    if(field==="paper_urls")return "论文链接格式无效，请检查链接和数量（最多 8 篇）。";
    if(field==="document_ids")return "PDF 文件标识无效，请重新上传文件（最多 8 篇）。";
    return "请求参数校验失败，请检查研究问题、论文链接和阅读设置。";
  });
  return [...new Set(messages)].slice(0,3).join("；")||"请求参数校验失败。";
}
async function api(path, options={}) {
  const response=await fetch(path,{...options,headers:{"Content-Type":"application/json",...options.headers}});
  if(!response.ok){let detail="请求失败";try{const body=await response.json();detail=apiErrorMessage(body.detail);}catch{}const error=new Error(detail);error.status=response.status;throw error;}
  return response.status===204?null:response.json();
}
function showError(error){$("error").textContent=error.message;$("error").hidden=false;}
function button(text, action, className="secondary"){const node=element("button",text,className);node.type="button";node.addEventListener("click",()=>Promise.resolve(action()).catch(showError));return node;}
function acceptEvent(id,event) {
  if(event.id<=(cursors.get(id)||0))return;
  cursors.set(id,event.id);
  if(event.kind==="queued"||event.kind==="running")drafts.delete(id);
  if(event.kind==="report_start"){const data=JSON.parse(event.message);drafts.set(id,{streamId:data.stream_id,text:""});}
  else if(event.kind==="report_delta"){const data=JSON.parse(event.message),draft=drafts.get(id);if(draft&&draft.streamId===data.stream_id)draft.text=(draft.text+data.text).slice(0,100000);}
  else if(event.kind==="context_budget")contextMetrics.set(id,JSON.parse(event.message));
  else {const cache=eventCache.get(id)||[];cache.push(event);eventCache.set(id,cache.slice(-80));}
}
function renderLive() {
  if(!selected)return;
  const draft=drafts.get(selected),node=$("draft-text");
  if(node){node.textContent=draft?.text||"正在检索与阅读论文…";}
  const metrics=contextMetrics.get(selected),meter=$("context-meter");
  if(meter&&metrics)meter.textContent="本轮上下文 "+metrics.input_bytes+" / "+metrics.max_input_bytes+" 字节 · 裁剪旧历史 "+metrics.dropped_items+" 项";
  const progress=$("progress-events");
  if(progress)progress.replaceChildren(...(eventCache.get(selected)||[]).slice(-60).map(e=>element("p",e.message,"event")));
}
function connectStream(id,active) {
  if(selectedConversation){if(stream)stream.close();stream=null;streamTask=null;return;}
  if(streamTask===id&&stream)return;
  if(stream){stream.close();stream=null;}streamTask=id;
  if(!active)return;
  stream=new EventSource("/api/tasks/"+id+"/stream?after="+(cursors.get(id)||0));
  const current=stream;
  current.addEventListener("task_event",event=>{if(selected!==id)return;try{const data=JSON.parse(event.data);acceptEvent(id,data);renderLive();if(["running","model_request","model_usage","context_budget","input_ready"].includes(data.kind)){clearTimeout(metadataTimer);metadataTimer=setTimeout(()=>updateLiveMetadata(id).catch(showError),150);}}catch(error){showError(error);}});
  current.addEventListener("done",()=>{current.close();if(stream===current)stream=null;lastDetailVersion=null;refresh();});
  current.onopen=()=>{if(selected===id&&$("connection-status"))$("connection-status").textContent="正在接收研究进度";};
  current.onerror=()=>{if(selected===id&&$("connection-status"))$("connection-status").textContent="连接中断，正在恢复；任务在后台继续。";};
}
async function updateLiveMetadata(id){
  const epoch=detailEpoch;
  const [task,catalog]=await Promise.all([api("/api/tasks/"+id),api("/api/tasks/"+id+"/evidence/catalog")]);
  if(selected!==id||epoch!==detailEpoch)return;
  if($("task-status"))$("task-status").textContent=states[task.status];
  if($("usage-status"))$("usage-status").textContent=usageText(task);
  for(const ref of catalog.evidence)if(!document.getElementById("e-"+ref.evidence_id))appendEvidence(ref,id);
  if(catalog.next_offset!==null&&!$("more-evidence"))addMoreEvidence(id,catalog.next_offset);
}
function addMoreEvidence(id,offset){
  let next=offset;
  const more=button("更多原文页",async()=>{const batch=await api("/api/tasks/"+id+"/evidence/catalog?offset="+next);if(selected!==id)return;for(const ref of batch.evidence)if(!document.getElementById("e-"+ref.evidence_id))appendEvidence(ref,id);next=batch.next_offset;if(next===null)more.remove();});
  more.id="more-evidence";more.hidden=!$("evidence-list").querySelector(".paper-evidence[open]");$("detail").append(more);
}
function appendEvidence(ref,id){
  const list=$("evidence-list");if(!list)return null;
  let group=[...list.querySelectorAll(".paper-evidence")].find(node=>node.dataset.paperId===ref.paper_id);
  if(!group){group=element("details",undefined,"paper-evidence");group.dataset.paperId=ref.paper_id;const summary=element("summary");summary.append(element("span",ref.title,"paper-title"),element("span","查看原文","paper-label"));group.append(summary,element("div",undefined,"paper-pages"));list.append(group);group.addEventListener("toggle",()=>{const more=$("more-evidence");if(more)more.hidden=!list.querySelector(".paper-evidence[open]");});}
  const node=evidenceNode(ref,id);group.querySelector(".paper-pages").append(node);return node;
}
async function loadTasks(){
  const [tasks,result]=await Promise.all([api("/api/tasks"),conversationsAvailable?api("/api/conversations"):Promise.resolve({conversations:[]})]);$("tasks").replaceChildren();
  for(const item of result.conversations){const node=button(undefined,()=>selectConversation(item.id),"task-button"+(item.id===selectedConversation?" selected":""));node.dataset.conversationId=item.id;node.title=item.title||"研究会话";node.setAttribute("aria-current",String(item.id===selectedConversation?"page":"false"));node.append(element("span",item.title||"研究会话","task-title"),element("small","连续会话"));$("tasks").append(node);}
  if(!tasks.length&&!result.conversations.length)$("tasks").append(element("p","研究记录会保存在这里。","empty-history"));
  const linkedTasks=new Set([...conversationCache.values()].flatMap(snapshot=>snapshot.tasks||[]).map(task=>task.id));
  for(const task of tasks){if(task.conversation_id||linkedTasks.has(task.id))continue;const node=button(undefined,async()=>{leaveConversation();selected=task.id;lastDetailVersion=null;setNavigation(false);await refresh();},"task-button"+(!selectedConversation&&task.id===selected?" selected":""));node.title=task.request.topic;node.setAttribute("aria-current",!selectedConversation&&task.id===selected?"page":"false");node.append(element("span",task.request.topic,"task-title"),element("small",states[task.status]));$("tasks").append(node);}
}
async function loadEvents(id){
  let cursor=cursors.get(id)||0;
  while(true){const batch=await api("/api/tasks/"+id+"/events?after="+cursor);if(!batch.length)break;for(const event of batch)acceptEvent(id,event);const next=batch.at(-1).id;if(next<=cursor)break;cursor=next;if(batch.length<200)break;}
}
function evidenceNode(ref,id){
  const details=element("details",undefined,"evidence");details.id="e-"+ref.evidence_id;
  const summary=element("summary");summary.append(element("span",ref.source_kind==="web"?"网页摘录":"原文第 "+ref.page+" 页","evidence-title"));details.append(summary);
  const body=element("div");details.append(body);let loaded=false,next=0,loading=false;
  async function readMore(){
    if(loading)return;loading=true;
    try{
      const result=await api("/api/tasks/"+id+"/evidence/"+encodeURIComponent(ref.evidence_id)+"?start="+next+"&length=4000");
      if(!loaded){
        if(ref.pdf_available){const link=element("a","打开 PDF 原件");link.href="/api/tasks/"+id+"/pdf?paper_id="+encodeURIComponent(ref.paper_id);link.target="_blank";link.rel="noopener noreferrer";body.append(link);}
        else if(result.source_url.startsWith("https://")){const link=element("a","查看网页来源");link.href=result.source_url;link.target="_blank";link.rel="noopener noreferrer";body.append(link);}
      }
      body.querySelector(".read-more")?.remove();body.append(element("pre",result.text));next=result.next_start;loaded=true;
      if(result.has_more)body.append(button("继续阅读本页",readMore,"secondary read-more"));
    }finally{loading=false;}
  }
  details.addEventListener("toggle",()=>{if(details.open&&!loaded)readMore().catch(showError);});
  return details;
}
async function showEvidence(id,evidenceId){
  let target=document.getElementById("e-"+evidenceId);
  if(!target){const item=await api("/api/tasks/"+id+"/evidence/"+encodeURIComponent(evidenceId));if(selected!==id)return;target=appendEvidence({...item,title:item.title||"原文证据"},id);}
  target.closest(".paper-evidence").open=true;target.open=true;target.scrollIntoView({behavior:window.matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth",block:"center"});
}
const workspaceLabels={present:"已提取",not_extracted:"本次未提取",not_reported:"核查范围内未报告",unavailable:"材料不可用",conflicting:"证据冲突",not_applicable:"不适用",comparable:"可比较",conditional:"有条件可比较",not_directly_comparable:"不能直接比较",insufficient_information:"信息不足",approved:"人工已核对",corrected:"人工已更正",rejected:"人工拒绝",uncertain:"人工尚不确定",unreviewed:"尚未人工核对",matched:"条件一致",different:"条件不同",unknown:"未知"};
const fieldLabels={contribution:"核心贡献",problem:"研究问题",method:"方法",results:"关键结果",limitations:"局限",task:"任务",dataset:"数据集",dataset_version:"数据集版本",split:"数据划分",metric:"指标",metric_direction:"指标方向",unit:"单位",evaluation_protocol:"评测协议",training_data:"训练数据",model_settings:"模型设置",hardware:"硬件",batch_size:"批大小",precision:"精度",context_length:"上下文长度",budget:"预算",timing:"计时口径",result:"结果",baseline:"基线",table_figure:"表 / 图"};
let workspaceLoadEpoch=0;
async function fetchWorkspace(id,revision){
  try{return await api("/api/tasks/"+id+"/workspace"+(revision?"/versions/"+revision:""));}
  catch(error){if(error.status===404)return null;throw error;}
}
function workspaceCurrent(context){return selected===context.id&&selectedConversation===context.conversationId&&context.root.isConnected;}
function workspaceButton(context,text,action,className="secondary"){
  return button(text,async()=>{if(workspaceCurrent(context))await action();},className);
}
function labelledInput(form,label,name,tag="input",value=""){
  const wrapper=element("label",label),input=element(tag);input.name=name;input.value=value;input.required=true;wrapper.append(input);form.append(wrapper);return input;
}
function formSubmit(form,context,text,action){
  const submit=element("button",text);submit.type="submit";form.append(submit);
  form.addEventListener("submit",async event=>{event.preventDefault();if(submit.disabled||!workspaceCurrent(context))return;submit.disabled=true;$("error").hidden=true;
    try{await action();}catch(error){if(workspaceCurrent(context))showError(error);}finally{submit.disabled=false;}
  });
}
async function replaceWorkspace(context,envelope){
  if(!workspaceCurrent(context))return;
  const next=workspaceNode(context.task,envelope,context.headRevision,context.view);context.root.replaceWith(next);
}
async function mutateWorkspace(context,path,body){
  try{return await api("/api/tasks/"+context.id+"/workspace/"+path,{method:"POST",body:JSON.stringify({expected_revision:context.envelope.revision,...body})});}
  catch(error){
    if(error.status===409&&workspaceCurrent(context)){
      const latest=await fetchWorkspace(context.id);
      if(latest&&workspaceCurrent(context)){context.headRevision=latest.revision;await replaceWorkspace(context,latest);showError(new Error("版本已更新，已载入最新版本。请重新核对后提交。"));}
      return null;
    }
    throw error;
  }
}
function claimNode(context,claim,editable=true){
  const section=element("section",undefined,"claim");section.dataset.claimId=claim.id;
  section.append(element("p",({author_result:"作者报告",synthesis:"系统综合",hypothesis:"待验证假设"})[claim.kind]||"主张","muted"),element("p",claim.statement,"statement"));
  section.append(element("p",workspaceLabels[claim.review_status]||"尚未人工核对","review-status"));
  if(claim.review_required)section.append(element("p","依据已更新，需复核","warning"));
  const assessments=context.payload.semantic_review?.assessments||[];
  for(const assessment of assessments.filter(item=>item.claim_index===claim.claim_index))section.append(element("p","模型语义提示（待人工核查）："+({supported:"支持",partial:"部分支持",unsupported:"未支持",uncertain:"不确定",contradicted:"相矛盾"}[assessment.label]||assessment.label)+" · "+assessment.rationale,"muted model-assessment"));
  const cited=new Set();
  for(const citation of claim.citations||[]){
    const ref=(context.payload.evidence||[]).find(item=>(item.id||item.evidence_id)===citation.evidence_id);
    if(ref&&typeof ref.text==="string"){
      const text=Array.from(ref.text).slice(citation.start,citation.end).join("");
      section.append(element("blockquote",text),element("p","PDF 页序号 "+ref.page+" · 原文字符 "+citation.start+"–"+citation.end,"muted"));cited.add(citation.evidence_id);
    }
  }
  if(!cited.size)for(const quote of claim.supporting_quotes||[])section.append(element("blockquote",quote));
  if(claim.limitations)section.append(element("p",claim.limitations,"claim-limit"));
  const refs=element("div",undefined,"citation-row");
  (claim.evidence_ids||[]).forEach((evidenceId,index)=>refs.append(workspaceButton(context,index===0?"回到原文":"原文 "+(index+1),()=>showEvidence(context.id,evidenceId),"evidence-link")));section.append(refs);
  if(selectedConversation)refs.append(workspaceButton(context,"追问这条判断",()=>bindConversationArtifact({task_id:context.id,revision:context.envelope.revision,claim_id:claim.id,payload_hash:context.envelope.payload_hash})));
  for(const review of (context.payload.reviews||[]).filter(item=>item.claim_id===claim.id)){
    const time=review.reviewed_at||review.created_at;
    const history=element("p",(review.stale?"旧审核，需复核 · ":"")+(workspaceLabels[review.decision]||review.decision)+" · "+review.reviewer+" · "+review.checked_scope+" · "+review.reason+(time?" · "+time:""),"review-record");section.append(history);
  }
  if(editable&&context.envelope.revision===context.headRevision&&!["queued","running"].includes(context.task.status)){
    const actions=element("div",undefined,"claim-actions");
    actions.append(workspaceButton(context,"我已核对",()=>openReview(context,claim,section,"approved")),workspaceButton(context,"指出问题",()=>openReview(context,claim,section,"corrected")),workspaceButton(context,"补查证据",()=>openFollowup(context,claim,section)));section.append(actions);
  }
  return section;
}
function openReview(context,claim,section,initialDecision){
  section.querySelector(".claim-editor")?.remove();const form=element("form",undefined,"claim-editor review-form");
  form.append(element("h4","人工核查记录"),element("p","核查仅针对当前主张与本次版本；请写明实际查看的页、表及条件。","muted"));
  const reviewer=labelledInput(form,"核查者","reviewer");reviewer.maxLength=200;
  const scope=labelledInput(form,"已核查范围（页 / 表 / 条件）","checked_scope","textarea");scope.maxLength=2000;
  const reason=labelledInput(form,"核查理由","reason","textarea");reason.maxLength=4000;
  const decision=labelledInput(form,"核查结论","decision","select");
  for(const key of ["approved","corrected","rejected","uncertain"]){const option=element("option",workspaceLabels[key]);option.value=key;decision.append(option);}decision.value=initialDecision;
  const correction=element("div",undefined,"correction-fields");form.append(correction);
  const statement=labelledInput(correction,"更正后的主张","statement","textarea",claim.statement);statement.maxLength=8000;
  const citations=labelledInput(correction,"原文位置（JSON；字符位置按 Unicode 码点）","citations","textarea",JSON.stringify(claim.citations||[],null,2));citations.spellcheck=false;
  const update=()=>{correction.hidden=decision.value!=="corrected";statement.required=citations.required=!correction.hidden;};decision.addEventListener("change",update);update();
  formSubmit(form,context,"保存核查并创建版本",async()=>{
    const body={claim_id:claim.id,reviewer:reviewer.value.trim(),checked_scope:scope.value.trim(),reason:reason.value.trim(),decision:decision.value};
    if(!body.reviewer||!body.checked_scope||!body.reason)throw new Error("请填写核查者、已核查范围和理由。");
    if(body.decision==="corrected"){
      body.statement=statement.value.trim();try{body.citations=JSON.parse(citations.value);}catch{throw new Error("原文位置必须是有效 JSON 数组。");}
      if(!body.statement||!Array.isArray(body.citations)||!body.citations.length)throw new Error("更正必须包含主张及原文位置。");
      for(const ref of body.citations)if(typeof ref.evidence_id!=="string"||!Number.isInteger(ref.start)||!Number.isInteger(ref.end)||ref.start<0||ref.end<=ref.start)throw new Error("请检查原文标识与起止字符位置。");
    }
    const result=await mutateWorkspace(context,"review",body);if(result&&workspaceCurrent(context)){context.headRevision=result.revision;await replaceWorkspace(context,result);}
  });form.append(workspaceButton(context,"取消核查",()=>form.remove()));section.append(form);reviewer.focus();
}
function openFollowup(context,claim,section){
  section.querySelector(".claim-editor")?.remove();const form=element("form",undefined,"claim-editor followup-form");
  form.append(element("h4","针对这条判断补查证据"),element("p",selectedConversation?"只读取此版本冻结材料；在原会话开启一轮研究，使用以下新预算。":"只读取本任务冻结材料；创建独立子任务并开启以下新预算。原判断保留，补证结果不会自动合并。","muted"));
  const question=labelledInput(form,"补查问题","question","textarea");question.maxLength=2000;
  const turns=labelledInput(form,"最多模型轮次","max_turns","input","4");turns.type="number";turns.min="2";turns.max="25";
  const calls=labelledInput(form,"最多工具调用","max_tool_calls","input","6");calls.type="number";calls.min="3";calls.max="50";
  const timeout=labelledInput(form,"时间上限（秒）","timeout_seconds","input","120");timeout.type="number";timeout.min="5";timeout.max="1800";
  formSubmit(form,context,"按此预算补查冻结材料",async()=>{
    if(!question.value.trim())throw new Error("请填写补查问题。");
    if(context.conversationId){
      const input=conversationInput(context.conversationId);input.sourcePolicy="existing";input.artifactRef={task_id:context.id,revision:context.envelope.revision,claim_id:claim.id,payload_hash:context.envelope.payload_hash};
      await postConversationMessage(context.conversationId,question.value.trim(),{topic:question.value.trim(),max_turns:Number(turns.value),max_tool_calls:Number(calls.value),timeout_seconds:Number(timeout.value),structured_reading:true,semantic_review:true});
      if(workspaceCurrent(context)){form.remove();await loadConversationSnapshot(context.conversationId);}return;
    }
    const result=await mutateWorkspace(context,"followups",{claim_id:claim.id,question:question.value.trim(),max_turns:Number(turns.value),max_tool_calls:Number(calls.value),timeout_seconds:Number(timeout.value),allow_new_sources:false});
    if(result&&workspaceCurrent(context)){selected=result.task.id;lastDetailVersion=null;await refresh();}
  });form.append(workspaceButton(context,"取消补查",()=>form.remove()));section.append(form);question.focus();
}
function workspaceField(context,label,field){
  const row=element("section",undefined,"reading-field");row.append(element("h4",label));
  if(!field){row.append(element("p","本次未提取","muted"));return row;}
  if(field.status!=="present"||field.reason)row.append(element("p",(workspaceLabels[field.status]||field.status)+(field.reason?" · "+field.reason:""),"muted"));
  for(const id of field.claim_ids||[]){const claim=context.payload.claims.find(item=>item.id===id);if(claim)row.append(claimNode(context,claim));}
  return row;
}
function workspaceCoverage(context){
  const details=element("details",undefined,"workspace-coverage");details.append(element("summary","材料覆盖与缺口"));
  details.append(element("p","解析页数和提供片段均不代表模型理解；语义提示与人工核查分别记录。","muted"));
  const plan=context.payload.plan||{};
  const questionStates={not_started:"尚未提供证据",evidence_provided:"已提供原文片段",answer_candidate:"已形成候选判断，待核查",unresolved:"尚未解决"};
  for(const question of plan.subquestions||[]){
    details.append(element("p","子问题："+(typeof question==="string"?question:question.question||question.id)+(question.status?" · "+(questionStates[question.status]||question.status):""),"muted"));
    for(const gap of question.gaps||[])details.append(element("p","缺口："+gap,"warning"));
  }
  if(plan.read_windows?.length){
    const exposed=new Set(plan.read_windows.map(item=>item.evidence_id));
    details.append(element("p","已保存 "+plan.read_windows.length+" 个向模型提供的原文窗口，涉及 "+exposed.size+" 个证据页；不代表全文已读或理解。","muted"));
  }
  for(const gap of plan.gaps||[])details.append(element("p","缺口："+(typeof gap==="string"?gap:gap.reason||gap.question),"warning"));
  const coverage=context.payload.coverage||plan.coverage||[];
  if(Array.isArray(coverage))for(const item of coverage){const p=element("p",item.paper_id||item.title||"材料","muted");if(Array.isArray(item.parsed_pages))p.append(document.createTextNode(" · 已解析页："+item.parsed_pages.join("、")));if(Array.isArray(item.provided_pages))p.append(document.createTextNode(" · 向模型提供片段的页："+item.provided_pages.join("、")));if(item.reason)p.append(document.createTextNode(" · "+item.reason));details.append(p);}
  if(!coverage.length&&!plan.read_windows?.length&&!plan.gaps?.length)details.append(element("p","未提供逐页覆盖记录，请逐条核查所引原文。","muted"));return details;
}
function workspaceNode(task,envelope,headRevision=envelope.revision,initialView="reading"){
  const root=element("section",undefined,"workspace");root.id="workspace";
  const context={id:task.id,conversationId:selectedConversation,task,envelope,payload:envelope.payload,root,headRevision,view:initialView};
  const heading=element("div",undefined,"workspace-heading");heading.append(element("h3","论文阅读工作台"),element("span","版本 "+envelope.revision+(envelope.revision<headRevision?" · 历史版本，只读":" · 当前版本"),"muted"));root.append(heading);
  if(envelope.revision<headRevision)root.append(element("p","历史引用保持冻结；当前依据已更新。","warning"));
  const tools=element("div",undefined,"workspace-tools"),versions=element("select");versions.className="workspace-version";versions.setAttribute("aria-label","产物版本");
  const current=element("option","版本 "+envelope.revision);current.value=envelope.revision;versions.append(current);
  versions.addEventListener("change",async()=>{
    const revision=versions.value;versions.disabled=true;
    try{const result=await fetchWorkspace(task.id,revision);if(result&&workspaceCurrent(context))await replaceWorkspace(context,result);}
    catch(error){if(workspaceCurrent(context))showError(error);}finally{versions.disabled=false;}
  });tools.append(versions,workspaceButton(context,"加入专题",()=>openTopicAdd(context)),workspaceButton(context,"查看专题",()=>openTopicList(context)));
  const download=element("a","导出此版本","download");download.href="/api/tasks/"+task.id+"/report.md?revision="+envelope.revision;tools.append(download);root.append(tools);
  if(selectedConversation)tools.append(workspaceButton(context,"追问此版本",()=>bindConversationArtifact({task_id:task.id,revision:envelope.revision,payload_hash:envelope.payload_hash})));
  api("/api/tasks/"+task.id+"/workspace/versions").then(result=>{
    if(!workspaceCurrent(context))return;versions.replaceChildren();for(const item of result.versions){const option=element("option","版本 "+item.revision+(item.created_at?" · "+item.created_at:""));option.value=item.revision;versions.append(option);context.headRevision=Math.max(context.headRevision,item.revision);}versions.value=envelope.revision;
  }).catch(error=>{if(workspaceCurrent(context))showError(error);});
  root.append(workspaceCoverage(context));
  const tabs=element("div",undefined,"workspace-tabs"),content=element("div",undefined,"workspace-content");tabs.setAttribute("aria-label","结果视图");root.append(tabs,content);
  function render(view){
    context.view=view;content.replaceChildren();for(const node of tabs.children)node.setAttribute("aria-pressed",String(node.dataset.view===view));
    if(view==="reading"){
      if(!context.payload.readcards?.length)content.append(element("p","此版本未提取结构化阅读卡；可在判断视图核对已有主张。","muted"));
      for(const card of context.payload.readcards||[]){const section=element("article",undefined,"readcard");section.append(element("h3",card.title));if(card.review_required)section.append(element("p","依据已更新，需复核","warning"));for(const key of ["contribution","problem","method","results","limitations"])section.append(workspaceField(context,fieldLabels[key],card[key]));content.append(section);}
    }else if(view==="experiments"){
      if(!context.payload.experiments?.length)content.append(element("p","本次未提取实验条件，不据此推断可比性。","muted"));
      for(const experiment of context.payload.experiments||[]){const article=element("article",undefined,"experiment");article.append(element("h3","实验 "+experiment.id));if(experiment.review_required)article.append(element("p","依据已更新，需复核","warning"));const wrap=element("div",undefined,"condition-scroll"),table=element("table",undefined,"condition-table");table.setAttribute("aria-label","实验条件 "+experiment.id);const head=element("tr");head.append(element("th","条件"),element("th","提取结果与依据"));table.append(head);for(const [key,field] of Object.entries(experiment.fields||{})){const row=element("tr"),cell=element("td");cell.append(workspaceField(context,fieldLabels[key]||key,field));row.append(element("th",fieldLabels[key]||key),cell);table.append(row);}wrap.append(table);article.append(wrap);content.append(article);}
    }else{
      if(context.payload.report?.decision==="insufficient_evidence")content.append(element("h3","证据不足"),element("p",context.payload.report.abstention_reason,"warning"));
      else if(context.payload.report?.summary)content.append(element("p",context.payload.report.summary,"report-summary"));
      for(const comparison of context.payload.comparisons||[]){const section=element("section",undefined,"comparison");section.append(element("h3",comparison.question),element("p",workspaceLabels[comparison.judgement]||comparison.judgement,"comparison-status"),element("p",comparison.reason));if(comparison.review_required)section.append(element("p","依据已更新，需复核","warning"));for(const check of comparison.condition_checks||[])section.append(element("p",(fieldLabels[check.field]||check.field)+"："+(workspaceLabels[check.status]||check.status)+" · "+check.reason,"muted"));content.append(section);}
      for(const claim of context.payload.claims||[])content.append(claimNode(context,claim));
      const limits=element("ul",undefined,"limitations");for(const item of [...(context.payload.report?.limitations||[]),...(context.payload.report?.open_questions||[])])limits.append(element("li",item));content.append(limits);
    }
  }
  for(const [view,label] of [["reading","阅读卡"],["experiments","实验条件"],["judgements","判断"]]){const tab=workspaceButton(context,label,()=>render(view),"workspace-tab");tab.dataset.view=view;tabs.append(tab);}render(initialView);return root;
}
async function openTopicAdd(context){
  context.root.querySelector(".topic-panel")?.remove();const panel=element("section",undefined,"topic-panel");context.root.append(panel);
  const result=await api("/api/topics");if(!workspaceCurrent(context)||!panel.isConnected)return;
  panel.append(element("h4","加入专题 · 固定版本 "+context.envelope.revision));const form=element("form",undefined,"topic-add-form");const select=labelledInput(form,"选择专题","topic_id","select");
  for(const topic of result.topics){const option=element("option",topic.title);option.value=topic.id;select.append(option);}panel.append(form);
  formSubmit(form,context,"保存此版本到专题",async()=>{if(!select.value)throw new Error("请先创建专题。");const topic=await api("/api/topics/"+encodeURIComponent(select.value)+"/items",{method:"POST",body:JSON.stringify({task_id:context.id,revision:context.envelope.revision})});if(workspaceCurrent(context))renderTopic(context,panel,topic);});
  const create=element("form",undefined,"topic-create-form"),title=labelledInput(create,"新专题名称","title"),description=labelledInput(create,"专题说明（可选）","description","textarea");title.maxLength=200;description.required=false;description.maxLength=2000;panel.append(create);
  formSubmit(create,context,"创建专题",async()=>{if(!title.value.trim())throw new Error("请填写专题名称。");const topic=await api("/api/topics",{method:"POST",body:JSON.stringify({title:title.value.trim(),description:description.value.trim()})});if(!workspaceCurrent(context))return;const option=element("option",topic.title);option.value=topic.id;select.append(option);select.value=topic.id;create.reset();});
}
function renderTopic(context,panel,topic){
  panel.replaceChildren(element("h4",topic.title),element("p",topic.description||"","muted"));
  if(!topic.items?.length)panel.append(element("p","尚无固定版本。","muted"));
  for(const item of topic.items||[]){const row=element("div",undefined,"topic-item");row.append(element("p",item.task_id+" · 固定版本 "+item.revision+(item.stale?" · 依据已更新（当前版本 "+item.head_revision+"），原引用未改变":" · 固定引用"),item.stale?"warning":"muted"));row.append(workspaceButton(context,"查看固定版本",async()=>{const id=item.task_id;leaveConversation();selected=id;lastDetailVersion=null;await loadTasks();await loadDetail();if(selected!==id)return;const version=await fetchWorkspace(id,item.revision);const current=$("workspace");if(selected===id&&current&&version){const task=await api("/api/tasks/"+id);if(selected===id&&current.isConnected)current.replaceWith(workspaceNode(task,version,item.head_revision,"judgements"));}}));panel.append(row);}
}
async function openTopicList(context){
  context.root.querySelector(".topic-panel")?.remove();const panel=element("section",undefined,"topic-panel");context.root.append(panel);const result=await api("/api/topics");if(!workspaceCurrent(context)||!panel.isConnected)return;
  panel.append(element("h4","研究专题"));if(!result.topics.length)panel.append(element("p","尚未创建专题，可将本版本加入新专题。","muted"));
  for(const topic of result.topics)panel.append(workspaceButton(context,topic.title,async()=>{const item=await api("/api/topics/"+encodeURIComponent(topic.id));if(workspaceCurrent(context)&&panel.isConnected)renderTopic(context,panel,item);}));
}

function conversationInput(id){if(!conversationInputs.has(id))conversationInputs.set(id,{text:"",sourcePolicy:"existing",artifactRef:null});return conversationInputs.get(id);}
function saveConversationInput(){
  if(!selectedConversation)return;const input=conversationInput(selectedConversation);input.text=$("conversation-input").value;input.sourcePolicy=$("conversation-source-policy").value;conversationScrolls.set(selectedConversation,window.scrollY);
}
function stopConversationStream(){clearTimeout(conversationReconnect);conversationReconnect=null;if(conversationStream)conversationStream.close();conversationStream=null;conversationStreamId=null;}
function leaveConversation(){saveConversationInput();selectedConversation=null;conversationEpoch+=1;stopConversationStream();try{localStorage.removeItem("openthesis-conversation");}catch{}}
function syncConversationComposer(){
  if(!selectedConversation)return;const input=conversationInput(selectedConversation),snapshot=conversationCache.get(selectedConversation);
  if($("conversation-input").value!==input.text)$("conversation-input").value=input.text;$("conversation-source-policy").value=input.sourcePolicy;$("conversation-send").disabled=conversationSending.has(selectedConversation);
  const ref=input.artifactRef;$("conversation-reference").hidden=!ref;$("conversation-reference").replaceChildren();
  if(ref){$("conversation-reference").append(document.createTextNode("追问依据："+ref.task_id+(ref.revision?" · 版本 "+ref.revision:"")+(ref.claim_id?" · 主张 "+ref.claim_id:"")),button("取消指定",()=>{input.artifactRef=null;syncConversationComposer();},"text-button"));}
  const pending=(snapshot?.turns||[]).filter(turn=>["queued","running"].includes(turn.status));
  $("conversation-queue").textContent=pending.length?"当前 "+pending.length+" 轮等待或执行中；继续发送将依次排队，每轮使用独立预算。":"每次追问开启独立执行预算。";
  $("conversation-send").textContent=pending.length?"加入队列":"发送";
  if(["archived","deleted"].includes(snapshot?.conversation.status)){$("conversation-send").disabled=true;$("conversation-queue").textContent="会话已归档或删除，当前为只读。";}
}
function bindConversationArtifact(ref){
  if(!selectedConversation)return;saveConversationInput();conversationInput(selectedConversation).artifactRef={...ref};syncConversationComposer();$("conversation-input").focus();
}
function conversationTurnKey(id,turnId){return id+":"+(turnId||"unknown");}
function conversationMessage(message){
  const article=element("article",undefined,"conversation-message "+(message.role==="user"?"user":"assistant"));article.dataset.messageId=message.id;
  article.append(element("p",message.role==="user"?"你":"OpenThesis","message-author"),element("p",message.content||"","message-content"));
  if(message.artifact_stale)article.append(element("p","依据已更新；这条历史回复仍引用旧版本。","warning"));
  if(message.artifact_ref){const ref={...message.artifact_ref};article.append(button("查看引用与产物",()=>loadConversationArtifact(ref)));}
  return article;
}
function renderConversation(id){
  if(selectedConversation!==id)return;const snapshot=conversationCache.get(id);if(!snapshot)return;
  const timeline=$("conversation-timeline"),open=new Set([...timeline.querySelectorAll("details[open]")].map(node=>node.dataset.turnId));
  const previousScroll=window.scrollY,follow=document.documentElement.scrollHeight-window.innerHeight-window.scrollY<100;
  $("conversation-title").textContent=snapshot.conversation.title||"研究会话";timeline.replaceChildren();
  const messages=snapshot.messages||[],turns=snapshot.turns||[],used=new Set();
  for(const turn of turns){
    const row=element("section",undefined,"conversation-turn");row.dataset.turnId=turn.id;row.append(element("p","第 "+turn.ordinal+" 轮 · "+(states[turn.status]||turn.status),"turn-status"));
    for(const message of messages.filter(message=>message.turn_id===turn.id&&message.role==="user")){row.append(conversationMessage(message));used.add(message.id);}
    const key=conversationTurnKey(id,turn.id),updates=conversationUpdates.get(key)||[];
    const notes=element("div",undefined,"research-notes");notes.setAttribute("aria-live","polite");for(const update of updates)notes.append(element("p",update.text,"research-note"));row.append(notes);
    const logs=element("details",undefined,"research-log");logs.dataset.turnId=turn.id;logs.open=open.has(turn.id);logs.append(element("summary","研究说明详情"));
    for(const update of updates)logs.append(element("p",update.text+(update.created_at?" · "+update.created_at:""),"event"));
    if(!updates.length)logs.append(element("p","本轮暂无已保存的公开研究说明。","muted"));row.append(logs);
    const superseded=messages.filter(message=>message.turn_id===turn.id&&message.role==="assistant"&&message.source==="superseded");
    if(superseded.length){const audit=element("details",undefined,"research-log superseded-replies");audit.append(element("summary","先前回复（已被本轮重试替代）"));for(const message of superseded){audit.append(conversationMessage(message));used.add(message.id);}row.append(audit);}
    const formal=messages.filter(message=>message.turn_id===turn.id&&message.role==="assistant"&&message.source!=="superseded");
    for(const message of formal){row.append(conversationMessage(message));used.add(message.id);}
    const draft=conversationDrafts.get(key);if(!formal.length&&draft?.text){row.append(element("p",["failed","cancelled"].includes(turn.status)?"未发布草稿 · 本轮已结束":"回答草稿 · 尚未完成引用校验","muted"),element("p",draft.text,"message-content conversation-draft"));}
    const task=(snapshot.tasks||[]).find(task=>task.id===turn.task_id);if(task?.error)row.append(element("p",task.error,"warning"));
    if(task){const usage=element("details",undefined,"runtime-details");usage.append(element("summary","本轮用量"),element("p",usageText(task),"muted"));row.append(usage);}
    const actions=element("div",undefined,"turn-actions");
    if(["queued","running"].includes(turn.status))actions.append(button(turn.status==="queued"?"取消排队":"取消本轮",()=>mutateConversationTurn(id,turn,"cancel")));
    if(["failed","cancelled","partial"].includes(turn.status))actions.append(button("重试本轮",()=>mutateConversationTurn(id,turn,"retry")));
    row.append(actions);timeline.append(row);
  }
  for(const message of messages)if(!used.has(message.id))timeline.append(conversationMessage(message));
  syncConversationComposer();
  // The input is outside the timeline, so event repaint never replaces its focus or selection.
  if(follow)window.scrollTo({top:document.documentElement.scrollHeight,behavior:"instant"});else window.scrollTo({top:previousScroll,behavior:"instant"});
}
async function loadConversationSnapshot(id,epoch=conversationEpoch){
  const generation=(conversationSnapshots.get(id)||0)+1;conversationSnapshots.set(id,generation);
  const current=()=>selectedConversation===id&&epoch===conversationEpoch&&conversationSnapshots.get(id)===generation;
  let snapshot=await api("/api/conversations/"+encodeURIComponent(id));if(!current())return null;
  let after=0;const messages=[...snapshot.messages];
  while(snapshot.next_after!==null&&snapshot.next_after!==undefined){
    if(!Number.isInteger(snapshot.next_after)||snapshot.next_after<=after)throw new Error("会话分页游标无效，请重新加载。");after=snapshot.next_after;
    const page=await api("/api/conversations/"+encodeURIComponent(id)+"/messages?after="+after+"&limit=200");if(!current())return null;
    messages.push(...page.messages);snapshot=page;
  }
  snapshot.messages=[...new Map(messages.map(message=>[message.id,message])).values()];
  for(const turn of snapshot.turns){const key=conversationTurnKey(id,turn.id);conversationAttempts.set(key,Math.max(turn.attempt||1,conversationAttempts.get(key)||0));}
  conversationCache.set(id,snapshot);renderConversation(id);return snapshot;
}
async function selectConversation(id){
  saveConversationInput();stopConversationStream();if(stream)stream.close();stream=null;streamTask=null;
  selectedConversation=id;selected=null;lastDetailVersion=null;workspaceLoadEpoch+=1;detailEpoch+=1;const epoch=++conversationEpoch;
  setView(true);$("detail").hidden=true;$("conversation-artifact").hidden=true;$("conversation-artifact").open=false;
  $("conversation-title").textContent="正在载入会话…";$("conversation-timeline").replaceChildren();syncConversationComposer();setNavigation(false);
  try{localStorage.setItem("openthesis-conversation",id);}catch{}
  const snapshot=await loadConversationSnapshot(id,epoch);if(!snapshot)return;
  window.scrollTo({top:conversationScrolls.get(id)||0,behavior:"instant"});
  connectConversationStream(id);loadConversationMemories(id,epoch).catch(error=>{if(selectedConversation===id&&epoch===conversationEpoch)showError(error);});
  await loadTasks();
}
async function loadConversationArtifact(ref){
  const id=selectedConversation,epoch=conversationEpoch,generation=++conversationArtifactEpoch;if(!id)return;
  selected=ref.task_id;lastDetailVersion=null;await loadDetail();
  if(selectedConversation!==id||epoch!==conversationEpoch||selected!==ref.task_id||generation!==conversationArtifactEpoch)return;
  if(ref.revision){const [workspace,head]=await Promise.all([fetchWorkspace(ref.task_id,ref.revision),fetchWorkspace(ref.task_id)]);if(selectedConversation!==id||epoch!==conversationEpoch||selected!==ref.task_id||generation!==conversationArtifactEpoch)return;const node=$("workspace");if(workspace&&node){const task=await api("/api/tasks/"+ref.task_id);if(selectedConversation!==id||epoch!==conversationEpoch||generation!==conversationArtifactEpoch||!node.isConnected)return;node.replaceWith(workspaceNode(task,workspace,head?.revision||workspace.revision,"judgements"));}}
  $("conversation-artifact").hidden=false;$("conversation-artifact").open=true;bindConversationArtifact(ref);
}
async function mutateConversationTurn(id,turn,action){
  const epoch=conversationEpoch;await api("/api/tasks/"+encodeURIComponent(turn.task_id)+"/"+action,{method:"POST"});
  if(selectedConversation===id&&epoch===conversationEpoch)await loadConversationSnapshot(id,epoch);
}
function acceptConversationEvent(id,event){
  if(event.conversation_id!==id||!Number.isInteger(event.id)||event.id<=(conversationCursors.get(id)||0))return;
  conversationCursors.set(id,event.id);const key=conversationTurnKey(id,event.turn_id),payload=event.payload||{},attempt=event.attempt||1;
  const previousAttempt=conversationAttempts.get(key)||0;if(attempt<previousAttempt)return;
  conversationAttempts.set(key,attempt);if(attempt>previousAttempt)conversationDrafts.delete(key);
  const draft=conversationDrafts.get(key);
  if(event.kind==="report_start")conversationDrafts.set(key,{attempt,streamId:payload.stream_id,text:""});
  if(event.kind==="answer_delta"&&draft&&attempt===draft.attempt&&payload.stream_id===draft.streamId)draft.text=(draft.text+String(payload.text||"")).slice(0,100000);
  if(event.kind==="research_update"&&typeof payload.text==="string"){
    const notes=conversationUpdates.get(key)||[];notes.push({text:payload.text,created_at:event.created_at});conversationUpdates.set(key,notes.slice(-12));
  }
  if(["message_accepted","turn_finished","turn_failed","memory_changed"].includes(event.kind)){
    const snapshot=conversationCache.get(id);if(snapshot){if(payload.message&&!snapshot.messages.some(message=>message.id===payload.message.id))snapshot.messages.push(payload.message);const turn=snapshot.turns.find(item=>item.id===event.turn_id);if(turn&&["turn_finished","turn_failed"].includes(event.kind))turn.status=payload.status||(event.kind==="turn_failed"?"failed":"completed");}
    if(event.kind==="turn_finished")conversationDrafts.delete(key);
    loadConversationSnapshot(id).catch(error=>{if(selectedConversation===id)showError(error);});
  }
  if(event.kind==="memory_changed")loadConversationMemories(id).catch(error=>{if(selectedConversation===id)showError(error);});
  renderConversation(id);
}
function connectConversationStream(id){
  if(selectedConversation!==id||conversationStreamId===id&&conversationStream)return;
  stopConversationStream();conversationStreamId=id;const epoch=conversationEpoch;
  const current=new EventSource("/api/conversations/"+encodeURIComponent(id)+"/stream?after="+(conversationCursors.get(id)||0));conversationStream=current;
  current.addEventListener("conversation_event",event=>{if(selectedConversation!==id||epoch!==conversationEpoch||conversationStream!==current)return;try{const value=JSON.parse(event.data);if(value.kind==="resync_required"){resync();return;}acceptConversationEvent(id,value);}catch(error){showError(error);}});
  async function resync(){
    current.close();if(conversationStream===current)conversationStream=null;
    try{const snapshot=await loadConversationSnapshot(id,epoch);if(!snapshot)return;conversationCursors.set(id,snapshot.event_cursor||0);connectConversationStream(id);}catch(error){if(selectedConversation===id&&epoch===conversationEpoch)showError(error);}
  }
  current.addEventListener("resync_required",resync);
  current.onopen=()=>{if(selectedConversation===id&&epoch===conversationEpoch)$("conversation-connection").textContent="正在接收研究更新";};
  current.onerror=()=>{current.close();if(conversationStream!==current)return;conversationStream=null;$("conversation-connection").textContent="连接中断，正在恢复；研究在后台继续。";conversationReconnect=setTimeout(()=>{if(selectedConversation===id&&epoch===conversationEpoch)connectConversationStream(id);},700+Math.random()*600);};
}
async function postConversationMessage(id,content,request){
  const input=conversationInput(id),body={content,source_policy:input.sourcePolicy,artifact_ref:input.artifactRef||undefined,request};
  const signature=JSON.stringify(body),pending=conversationSubmissions.get(id);
  const key=pending?.signature===signature?pending.key:(globalThis.crypto?.randomUUID?.()||Date.now()+"-"+Math.random());
  conversationSubmissions.set(id,{signature,key});
  const result=await api("/api/conversations/"+encodeURIComponent(id)+"/messages",{method:"POST",body:JSON.stringify({...body,idempotency_key:key})});
  conversationSubmissions.delete(id);return result;
}
$("conversation-input").addEventListener("input",saveConversationInput);
$("conversation-source-policy").addEventListener("change",saveConversationInput);
$("conversation-form").addEventListener("submit",async event=>{
  event.preventDefault();const id=selectedConversation,epoch=conversationEpoch,submit=$("conversation-send");if(!id||conversationSending.has(id))return;
  saveConversationInput();const input=conversationInput(id),content=input.text.trim();if(!content){showError(new Error("请输入追问内容。"));return;}
  conversationSending.add(id);submit.disabled=true;$("error").hidden=true;
  try{await postConversationMessage(id,content);if(input.text.trim()===content)input.text="";if(selectedConversation===id&&epoch===conversationEpoch)await loadConversationSnapshot(id,epoch);}
  catch(error){if(selectedConversation===id&&epoch===conversationEpoch)showError(error);}finally{conversationSending.delete(id);if(selectedConversation===id)syncConversationComposer();}
});
async function loadConversationMemories(id,epoch=conversationEpoch){
  const snapshot=conversationCache.get(id),scopes=[["global",null],["conversation",id]];if(snapshot?.conversation.topic_id)scopes.push(["topic",snapshot.conversation.topic_id]);
  const results=await Promise.all(scopes.map(([scope,scopeId])=>api("/api/longterm-memories?scope="+scope+(scopeId?"&scope_id="+encodeURIComponent(scopeId):"")+"&status=active")));
  if(selectedConversation!==id||epoch!==conversationEpoch)return;
  const node=$("conversation-memories");node.replaceChildren();
  for(let i=0;i<results.length;i++)for(const memory of results[i].memories){const row=element("div",undefined,"memory-item");row.append(element("p",({global:"全局偏好",topic:"专题",conversation:"本会话"}[memory.scope]||memory.scope)+" · "+memory.key+"："+memory.content),element("p","来源："+memory.origin+" · 版本 "+memory.revision,"muted"));for(const source of memory.sources||[])row.append(element("p",JSON.stringify(source),"muted memory-source"));row.append(button("撤销后续使用",async()=>{try{await api("/api/longterm-memories/"+encodeURIComponent(memory.id)+"/revoke",{method:"POST",body:JSON.stringify({expected_revision:memory.revision})});}catch(error){if(error.status!==409)throw error;if(selectedConversation===id&&epoch===conversationEpoch)showError(new Error("记忆已更新，请重新核对当前版本。"));}if(selectedConversation===id&&epoch===conversationEpoch)await loadConversationMemories(id,epoch);}));node.append(row);}
  if(!node.children.length)node.append(element("p","当前作用域暂无有效记忆。","muted"));
}

async function loadDetail(){
  if(!selected)return;const id=selected,conversationId=selectedConversation,epoch=++workspaceLoadEpoch,task=await api("/api/tasks/"+id),version=id+":"+task.updated_at;
  if(selected!==id||selectedConversation!==conversationId||epoch!==workspaceLoadEpoch)return;
  if(version===lastDetailVersion)return;
  const [_,catalog,workspace]=await Promise.all([loadEvents(id),api("/api/tasks/"+id+"/evidence/catalog"),fetchWorkspace(id)]);
  if(selected!==id||selectedConversation!==conversationId||epoch!==workspaceLoadEpoch)return;lastDetailVersion=version;detailEpoch+=1;setView(true);
  const panel=$("detail");panel.replaceChildren(element("h2",task.request.topic));
  const status=element("span",states[task.status],"badge");status.id="task-status";panel.append(status);
  const diagnostics=element("details",undefined,"runtime-details");diagnostics.append(element("summary","运行详情"));
  const usage=element("p",usageText(task),"muted");usage.id="usage-status";diagnostics.append(usage);
  const meter=element("p","","muted");meter.id="context-meter";diagnostics.append(meter);panel.append(diagnostics);
  if(task.mode==="demo")panel.append(element("p","演示材料，未调用真实模型。","warning"));
  if(task.error)panel.append(element("p",task.error,"warning"));
  const actions=element("div",undefined,"actions"),active=["queued","running"].includes(task.status);
  if(conversationsAvailable&&!selectedConversation)actions.append(button("继续此研究",async()=>{const epoch=conversationEpoch;const conversation=await api("/api/conversations",{method:"POST",body:JSON.stringify({task_id:id})});if(selected===id&&epoch===conversationEpoch)await selectConversation(conversation.id);}));
  if(active)actions.append(button("取消任务",async()=>{await api("/api/tasks/"+id+"/cancel",{method:"POST"});lastDetailVersion=null;await refresh();}));
  if(["failed","cancelled","partial"].includes(task.status))actions.append(button("重试本次任务",async()=>{await api("/api/tasks/"+id+"/retry",{method:"POST"});lastDetailVersion=null;await refresh();}));
  if(task.report||workspace){const a=element("a","导出报告","download");a.href="/api/tasks/"+id+"/report.md"+(workspace?"?revision="+workspace.revision:"");a.setAttribute("aria-label","导出 Markdown 报告");actions.append(a);}panel.append(actions);
  const progress=element("details",undefined,"research-log");progress.append(element("summary","研究记录"));
  const log=element("div");log.id="progress-events";progress.append(log);panel.append(progress);
  if(!task.report){
    const connection=element("p",active?"正在连接实时进度":"任务已结束","muted");connection.id="connection-status";panel.append(connection);
    const heading=element("div",undefined,"report-heading");heading.append(element("h3","报告草稿"),element("span","尚未完成引用校验"));panel.append(heading);
    const draft=element("pre",undefined,"draft-text");draft.id="draft-text";draft.setAttribute("aria-live","polite");panel.append(draft);
  }
  if(workspace){if(!task.report)panel.append(element("p","本次运行尚未发布，以下为上次已发布版本。","muted"));panel.append(workspaceNode(task,workspace));
  }else if(task.report?.decision==="insufficient_evidence"){
    panel.append(element("h3","证据不足","section-title"),element("p",task.report.abstention_reason,"warning"));
    const limits=element("ul",undefined,"limitations");for(const text of [...(task.report.limitations||[]),...(task.report.open_questions||[])])limits.append(element("li",text));panel.append(limits);
  }else if(task.report){
    const report=task.report,heading=element("div",undefined,"report-heading");heading.append(element("h3","研究报告"),element("span","原文引用已检查；语义仍需核验"));panel.append(heading,element("p",report.summary,"report-summary"));
    panel.append(element("p",(report.coverage==="sufficient"?"覆盖：模型判断充分":"覆盖：有限")+" · "+(task.usage.summary_policy==="claim_bound_v1"?"摘要绑定已引用主张":"旧版摘要未做主张绑定"),"muted"));
    const citations=new Map();for(const claim of report.claims)for(const id of claim.evidence_ids)if(!citations.has(id))citations.set(id,citations.size+1);
    for(const claim of report.claims){const section=element("section",undefined,"claim");section.append(element("p",({author_result:"作者报告",synthesis:"系统综合",hypothesis:"待验证假设"})[claim.kind]||"未分类主张","muted"),element("p",claim.statement,"statement"));for(const quote of claim.supporting_quotes)section.append(element("blockquote",quote));if(claim.limitations)section.append(element("p",claim.limitations,"claim-limit"));const row=element("div",undefined,"citation-row");for(const evidenceId of claim.evidence_ids)row.append(button("来源 "+citations.get(evidenceId),()=>showEvidence(id,evidenceId),"evidence-link"));section.append(row);panel.append(section);}
    const limits=element("ul",undefined,"limitations");for(const text of [...report.limitations,...report.open_questions])limits.append(element("li",text));panel.append(element("h3","局限与待研究问题","section-title"),limits);
  }
  panel.append(element("h3","文献与证据","section-title"));const evidenceList=element("div");evidenceList.id="evidence-list";panel.append(evidenceList);
  let next=catalog.next_offset;for(const ref of catalog.evidence)appendEvidence(ref,id);
  if(next!==null)addMoreEvidence(id,next);
  renderLive();connectStream(id,active);
}
async function refresh(){
  if(busy){refreshQueued=true;return;}busy=true;
  try{await loadTasks();if(selectedConversation)await loadConversationSnapshot(selectedConversation);else await loadDetail();}catch(error){showError(error);}finally{busy=false;if(refreshQueued){refreshQueued=false;refresh();}}
}
let pendingResearch=null;
$("research-form").addEventListener("submit",async event=>{
  event.preventDefault();const submit=event.submitter||$("start-research"),epoch=conversationEpoch;submit.disabled=true;$("error").hidden=true;
  try{
    const urls=$("paper-urls").value.split(/\s+/).filter(Boolean),files=[...$("pdf-files").files];
    if(urls.length+files.length>8)throw new Error("每项任务最多输入 8 篇论文。");
    if(!$("topic").value.trim()&&!urls.length&&!files.length)throw new Error("请输入研究问题、论文链接或选择 PDF。");
    const subquestions=$("subquestions").value.split(/\n/).map(text=>text.trim()).filter(Boolean);
    if(subquestions.length>6||subquestions.some(text=>Array.from(text).length>500))throw new Error("子问题最多 6 条，每条最多 500 个字符。");
    const documentIds=[];
    for(let i=0;i<files.length;i++){$("upload-status").textContent="正在上传 "+(i+1)+"/"+files.length+"："+files[i].name;const item=await api("/api/documents",{method:"POST",headers:{"Content-Type":"application/pdf"},body:files[i]});documentIds.push(item.document_id);}
    const request={topic:$("topic").value.trim()||"请分析输入论文的方法、实验结果与局限。",paper_urls:urls,document_ids:documentIds,max_papers:Number($("max-papers").value),allow_cloud_knowledge:$("allow-cloud-knowledge").checked,structured_reading:true,semantic_review:true,subquestions};
    if(conversationsAvailable){
      const signature=JSON.stringify(request);if(!pendingResearch||pendingResearch.signature!==signature)pendingResearch={signature,conversation:null};
      if(!pendingResearch.conversation)pendingResearch.conversation=await api("/api/conversations",{method:"POST",body:JSON.stringify({title:request.topic.slice(0,200)})});
      const conversation=pendingResearch.conversation;await postConversationMessage(conversation.id,request.topic,request);pendingResearch=null;
      if(epoch===conversationEpoch)await selectConversation(conversation.id);else await loadTasks();
    }else{
      const task=await api("/api/tasks",{method:"POST",body:JSON.stringify(request)});if(epoch===conversationEpoch){leaveConversation();selected=task.id;lastDetailVersion=null;await refresh();}
    }
    $("upload-status").textContent=files.length?"PDF 已保存，全文不会直接进入模型上下文。":"";
  }catch(error){showError(error);}finally{submit.disabled=false;}
});
async function loadMemories(){const items=await api("/api/memories");$("memories").replaceChildren();for(const item of items){const row=element("div",undefined,"memory-item");row.append(element("span",item.key+"："+item.content),button("删除",async()=>{await api("/api/memories/"+encodeURIComponent(item.key),{method:"DELETE"});await loadMemories();}));$("memories").append(row);}}
$("memory-form").addEventListener("submit",async event=>{event.preventDefault();try{await api("/api/memories",{method:"PUT",body:JSON.stringify({key:$("memory-key").value,content:$("memory-content").value})});event.target.reset();await loadMemories();}catch(error){showError(error);}});
api("/health").then(health=>{$("mode").textContent=health.mode==="demo"?"演示模式":"本地研究工作台";$("cloud-knowledge-option").hidden=!health.cloud_knowledge_available;conversationsAvailable=health.conversations_available===true;if(conversationsAvailable){let id;try{id=localStorage.getItem("openthesis-conversation");}catch{}if(id&&!selectedConversation&&!selected)selectConversation(id).catch(error=>{leaveConversation();setView(false);showError(error);});else loadTasks().catch(showError);}}).catch(showError);
window.addEventListener("beforeunload",()=>{stream?.close();stopConversationStream();});
const narrow=window.matchMedia("(max-width: 800px)");
function setNavigation(open){
  const show=open&&narrow.matches;document.body.classList.toggle("sidebar-open",show);$("sidebar-scrim").hidden=!show;$("menu-toggle").setAttribute("aria-expanded",String(show));$("sidebar").inert=narrow.matches&&!show;
  if(show)$("new-research").focus();
}
$("menu-toggle").addEventListener("click",()=>setNavigation($("menu-toggle").getAttribute("aria-expanded")!=="true"));
$("sidebar-scrim").addEventListener("click",()=>{setNavigation(false);$("menu-toggle").focus();});
narrow.addEventListener("change",()=>setNavigation(false));setNavigation(false);
document.addEventListener("keydown",event=>{
  if(!document.body.classList.contains("sidebar-open"))return;
  if(event.key==="Escape"){setNavigation(false);$("menu-toggle").focus();}
  if(event.key==="Tab"){const nodes=[...$("sidebar").querySelectorAll("a,button,input,summary")].filter(node=>node.getClientRects().length&&!node.disabled);const first=nodes[0],last=nodes.at(-1);if(event.shiftKey&&document.activeElement===first){last.focus();event.preventDefault();}else if(!event.shiftKey&&document.activeElement===last){first.focus();event.preventDefault();}}
});
$("new-research").addEventListener("click",()=>{
  leaveConversation();selected=null;lastDetailVersion=null;detailEpoch+=1;workspaceLoadEpoch+=1;clearTimeout(metadataTimer);if(stream)stream.close();stream=null;streamTask=null;
  $("upload-status").textContent="";$("error").hidden=true;$("links-panel").hidden=true;$("links-toggle").setAttribute("aria-expanded","false");renderFiles();setView(false);setNavigation(false);$("topic").focus();loadTasks().catch(showError);
});
$("attach-pdf").addEventListener("click",()=>$("pdf-files").click());
$("links-toggle").addEventListener("click",()=>{const open=$("links-panel").hidden;$("links-panel").hidden=!open;$("links-toggle").setAttribute("aria-expanded",String(open));if(open)$("paper-urls").focus();});
function renderFiles(){
  const files=[...$("pdf-files").files];$("selected-files").replaceChildren();
  files.forEach((file,index)=>{const chip=element("div",undefined,"file-chip");const remove=button("×",()=>{const transfer=new DataTransfer();files.forEach((item,i)=>{if(i!==index)transfer.items.add(item);});$("pdf-files").files=transfer.files;renderFiles();},"remove-file");remove.setAttribute("aria-label","移除 "+file.name);chip.append(element("span",file.name),remove);$("selected-files").append(chip);});
}
$("pdf-files").addEventListener("change",renderFiles);
refresh();loadMemories().catch(showError);setInterval(()=>loadTasks().catch(showError),5000);
