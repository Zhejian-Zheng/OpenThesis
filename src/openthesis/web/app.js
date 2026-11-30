const $ = (id) => document.getElementById(id);
let selected = null, busy = false, refreshQueued = false, lastDetailVersion = null;
let stream = null, streamTask = null;
let metadataTimer = null, detailEpoch = 0;
const eventCache = new Map(), cursors = new Map(), drafts = new Map(), contextMetrics = new Map();
const states = {queued:"排队中",running:"研究中",completed:"已完成",partial:"证据有限",failed:"失败",cancelled:"已取消"};
function usageText(task){return "第 "+task.attempts+" 次执行；工具 "+task.usage.tool_calls+" / "+task.request.max_tool_calls+"；模型 "+task.usage.model_requests+" / "+task.request.max_turns+"；已报告 "+task.usage.total_tokens+" tokens";}
function setView(research){$("new-view").hidden=research;$("detail").hidden=!research;$("main").dataset.view=research?"research":"new";}
function element(tag, text, className) {const node=document.createElement(tag);if(text!==undefined)node.textContent=text;if(className)node.className=className;return node;}
function apiErrorMessage(detail) {
  if(typeof detail==="string")return detail;
  if(!Array.isArray(detail))return "请求失败";
  const errors=detail.filter(item=>item&&typeof item==="object");
  if(errors.some(item=>item.type==="extra_forbidden"&&Array.isArray(item.loc)&&item.loc[0]==="body"&&["allow_cloud_knowledge","paper_urls","document_ids"].includes(item.loc[1])))return "服务端版本较旧，无法接收当前网页的请求。请重启 OpenThesis，再刷新页面。";
  const messages=errors.map(item=>{
    const field=Array.isArray(item.loc)?item.loc[1]:null;
    if(field==="topic")return item.type==="string_too_long"?"研究问题最多输入 2000 个字符。":"研究问题不能为空，请输入要研究的内容。";
    if(field==="max_papers")return "精读篇数必须为 1–8 之间的整数。";
    if(field==="paper_urls")return "论文链接格式无效，请检查链接和数量（最多 8 篇）。";
    if(field==="document_ids")return "PDF 文件标识无效，请重新上传文件（最多 8 篇）。";
    return "请求参数校验失败，请检查研究问题、论文链接和阅读设置。";
  });
  return [...new Set(messages)].slice(0,3).join("；")||"请求参数校验失败。";
}
async function api(path, options={}) {
  const response=await fetch(path,{...options,headers:{"Content-Type":"application/json",...options.headers}});
  if(!response.ok){let detail="请求失败";try{const body=await response.json();detail=apiErrorMessage(body.detail);}catch{}throw new Error(detail);}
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
  const tasks=await api("/api/tasks");$("tasks").replaceChildren();
  if(!tasks.length)$("tasks").append(element("p","研究记录会保存在这里。","empty-history"));
  for(const task of tasks){const node=button(undefined,async()=>{selected=task.id;setNavigation(false);await refresh();},"task-button"+(task.id===selected?" selected":""));node.title=task.request.topic;node.setAttribute("aria-current",task.id===selected?"page":"false");node.append(element("span",task.request.topic,"task-title"),element("small",states[task.status]));$("tasks").append(node);}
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
async function loadDetail(){
  if(!selected)return;const id=selected,task=await api("/api/tasks/"+id),version=id+":"+task.updated_at;
  if(version===lastDetailVersion)return;
  const [_,catalog]=await Promise.all([loadEvents(id),api("/api/tasks/"+id+"/evidence/catalog")]);
  if(selected!==id)return;lastDetailVersion=version;detailEpoch+=1;setView(true);
  const panel=$("detail");panel.replaceChildren(element("h2",task.request.topic));
  const status=element("span",states[task.status],"badge");status.id="task-status";panel.append(status);
  const diagnostics=element("details",undefined,"runtime-details");diagnostics.append(element("summary","运行详情"));
  const usage=element("p",usageText(task),"muted");usage.id="usage-status";diagnostics.append(usage);
  const meter=element("p","","muted");meter.id="context-meter";diagnostics.append(meter);panel.append(diagnostics);
  if(task.mode==="demo")panel.append(element("p","演示材料，未调用真实模型。","warning"));
  if(task.error)panel.append(element("p",task.error,"warning"));
  const actions=element("div",undefined,"actions"),active=["queued","running"].includes(task.status);
  if(active)actions.append(button("取消任务",async()=>{await api("/api/tasks/"+id+"/cancel",{method:"POST"});lastDetailVersion=null;await refresh();}));
  if(["failed","cancelled","partial"].includes(task.status))actions.append(button("继续研究",async()=>{await api("/api/tasks/"+id+"/retry",{method:"POST"});lastDetailVersion=null;await refresh();}));
  if(task.report){const a=element("a","导出报告","download");a.href="/api/tasks/"+id+"/report.md";a.setAttribute("aria-label","导出 Markdown 报告");actions.append(a);}panel.append(actions);
  const progress=element("details",undefined,"research-log");progress.append(element("summary","研究记录"));
  const log=element("div");log.id="progress-events";progress.append(log);panel.append(progress);
  if(!task.report){
    const connection=element("p",active?"正在连接实时进度":"任务已结束","muted");connection.id="connection-status";panel.append(connection);
    const heading=element("div",undefined,"report-heading");heading.append(element("h3","报告草稿"),element("span","尚未完成引用校验"));panel.append(heading);
    const draft=element("pre",undefined,"draft-text");draft.id="draft-text";draft.setAttribute("aria-live","polite");panel.append(draft);
  }else{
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
  try{await loadTasks();await loadDetail();}catch(error){showError(error);}finally{busy=false;if(refreshQueued){refreshQueued=false;refresh();}}
}
$("research-form").addEventListener("submit",async event=>{
  event.preventDefault();const submit=event.submitter;submit.disabled=true;$("error").hidden=true;
  try{
    const urls=$("paper-urls").value.split(/\s+/).filter(Boolean),files=[...$("pdf-files").files];
    if(urls.length+files.length>8)throw new Error("每项任务最多输入 8 篇论文。");
    if(!$("topic").value.trim()&&!urls.length&&!files.length)throw new Error("请输入研究问题、论文链接或选择 PDF。");
    const documentIds=[];
    for(let i=0;i<files.length;i++){$("upload-status").textContent="正在上传 "+(i+1)+"/"+files.length+"："+files[i].name;const item=await api("/api/documents",{method:"POST",headers:{"Content-Type":"application/pdf"},body:files[i]});documentIds.push(item.document_id);}
    const task=await api("/api/tasks",{method:"POST",body:JSON.stringify({topic:$("topic").value.trim()||"请分析输入论文的方法、实验结果与局限。",paper_urls:urls,document_ids:documentIds,max_papers:Number($("max-papers").value),allow_cloud_knowledge:$("allow-cloud-knowledge").checked})});
    selected=task.id;$("upload-status").textContent=files.length?"PDF 已保存，全文不会直接进入模型上下文。":"";await refresh();
  }catch(error){showError(error);}finally{submit.disabled=false;}
});
async function loadMemories(){const items=await api("/api/memories");$("memories").replaceChildren();for(const item of items){const row=element("div",undefined,"memory-item");row.append(element("span",item.key+"："+item.content),button("删除",async()=>{await api("/api/memories/"+encodeURIComponent(item.key),{method:"DELETE"});await loadMemories();}));$("memories").append(row);}}
$("memory-form").addEventListener("submit",async event=>{event.preventDefault();try{await api("/api/memories",{method:"PUT",body:JSON.stringify({key:$("memory-key").value,content:$("memory-content").value})});event.target.reset();await loadMemories();}catch(error){showError(error);}});
api("/health").then(health=>{$("mode").textContent=health.mode==="demo"?"演示模式":"本地研究工作台";$("cloud-knowledge-option").hidden=!health.cloud_knowledge_available;}).catch(showError);
window.addEventListener("beforeunload",()=>stream?.close());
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
  selected=null;lastDetailVersion=null;detailEpoch+=1;clearTimeout(metadataTimer);if(stream)stream.close();stream=null;streamTask=null;
  $("research-form").reset();$("max-papers").value="3";$("allow-cloud-knowledge").checked=false;$("upload-status").textContent="";$("error").hidden=true;$("links-panel").hidden=true;$("links-toggle").setAttribute("aria-expanded","false");renderFiles();setView(false);setNavigation(false);$("topic").focus();loadTasks().catch(showError);
});
$("attach-pdf").addEventListener("click",()=>$("pdf-files").click());
$("links-toggle").addEventListener("click",()=>{const open=$("links-panel").hidden;$("links-panel").hidden=!open;$("links-toggle").setAttribute("aria-expanded",String(open));if(open)$("paper-urls").focus();});
function renderFiles(){
  const files=[...$("pdf-files").files];$("selected-files").replaceChildren();
  files.forEach((file,index)=>{const chip=element("div",undefined,"file-chip");const remove=button("×",()=>{const transfer=new DataTransfer();files.forEach((item,i)=>{if(i!==index)transfer.items.add(item);});$("pdf-files").files=transfer.files;renderFiles();},"remove-file");remove.setAttribute("aria-label","移除 "+file.name);chip.append(element("span",file.name),remove);$("selected-files").append(chip);});
}
$("pdf-files").addEventListener("change",renderFiles);
refresh();loadMemories().catch(showError);setInterval(()=>loadTasks().catch(showError),5000);
