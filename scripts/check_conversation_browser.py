"""Exercise continuous research conversations with real DOM and isolated API fixtures."""

# ruff: noqa: E501
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import check_workspace_browser as browser

HARNESS = (
    browser.HARNESS.split("let head=envelope()")[0]
    + r"""
let head=envelope(), serial=0, sequence=0, holdConversation=null, holdVersion=null, memoryConflict=false, failMessage=false;
const conversations=new Map(), streams=[];
function task(id='t1'){return {id,status:'completed',updated_at:'v1',request:{topic:id==='t1'?'Legacy task':'Research '+id,max_tool_calls:6,max_turns:4},usage:{tool_calls:2,model_requests:1,total_tokens:100},attempts:1,report};}
function snapshot(id){return conversations.get(id);}
function page(id,after=0){const value=structuredClone(snapshot(id));value.messages=value.messages.filter(message=>(message.seq||1)>after).slice(0,200);value.next_after=value.messages.length===200?value.messages.at(-1).seq:null;return value;}
const memoryRows=[{id:'memory-global',revision:1,key:'Language',content:'Chinese',scope:'global',scope_id:null,status:'active',origin:'user_declared',sources:[]},{id:'memory-conversation',revision:1,key:'Constraint',content:'Use held-out data',scope:'conversation',scope_id:'other',status:'active',origin:'user_declared',sources:[]}];
function response(body,status=200){return {ok:status>=200&&status<300,status,json:async()=>structuredClone(body)};}
function create(id){const value={conversation:{id,title:'Conversation '+id,status:'active'},messages:[],turns:[],tasks:[],event_cursor:0};conversations.set(id,value);return value;}
function finish(id,noReport=false){const value=snapshot(id),turn=value.turns.at(-1);turn.status='completed';value.tasks.find(t=>t.id===turn.task_id).status='completed';const message={id:'a'+turn.id,conversation_id:id,seq:value.messages.length+1,role:'assistant',turn_id:turn.id,content:noReport?'Acknowledged condition.':'Final '+turn.ordinal,kind:noReport?'acknowledgement':'answer',artifact_ref:noReport?null:{task_id:turn.task_id,revision:1},source:'research',created_at:'2026-12-02'};value.messages.push(message);emit(id,'turn_finished',{message},turn);}
function emit(id,kind,payload,turn=snapshot(id).turns.at(-1),attempt=1,eventId=null){const value=snapshot(id),event={id:eventId??++sequence,conversation_id:id,turn_id:turn?.id,task_id:turn?.task_id,attempt,kind,payload,created_at:'2026-12-02'};value.event_cursor=Math.max(value.event_cursor,event.id);for(const stream of streams.filter(s=>!s.closed&&s.url.includes('/'+id+'/stream')))stream.dispatchEvent(new MessageEvent('conversation_event',{data:JSON.stringify(event)}));return event;}
class FakeEventSource extends EventTarget{constructor(url){super();this.url=url;this.closed=false;streams.push(this);}close(){this.closed=true;}}
window.EventSource=FakeEventSource;
window.fetch=async(path,options={})=>{
 const method=options.method||'GET',body=options.body?JSON.parse(options.body):null;requests.push({path,method,body});
 if(path==='/health')return response({mode:'demo',cloud_knowledge_available:false,conversations_available:true});
 if(path==='/api/memories')return response([]);
 if(path.match(/\/api\/longterm-memories\/[^/]+\/revoke$/)){const row=memoryRows.find(item=>item.id===path.split('/')[3]);if(memoryConflict){memoryConflict=false;row.revision++;return response({detail:'Revision conflict'},409);}if(body.expected_revision!==row.revision)return response({detail:'Wrong revision'},409);row.status='revoked';return response(row);}
 if(path.startsWith('/api/longterm-memories?')){const url=new URL(path,'https://fixture.invalid');return response({memories:memoryRows.filter(row=>row.status==='active'&&row.scope===url.searchParams.get('scope')&&(row.scope==='global'||row.scope_id===url.searchParams.get('scope_id')))});} 
 if(path==='/api/conversations'&&method==='POST'){const value=create('v'+(++serial));if(body.task_id){const t=task(body.task_id);value.tasks.push(t);value.turns.push({id:'imported',ordinal:1,task_id:t.id,status:'completed',attempt:1});value.messages.push({id:'old',role:'assistant',content:report.summary,artifact_ref:{task_id:t.id,revision:1},turn_id:'imported'});}return response(value.conversation);}
 if(path==='/api/conversations')return response({conversations:[...conversations.values()].map(v=>v.conversation)});
 if(path.match(/^\/api\/conversations\/[^/]+\/messages$/)&&method==='POST'){if(failMessage){failMessage=false;return response({detail:'Temporary failure'},503);}const id=path.split('/')[3],value=snapshot(id),ordinal=value.turns.length+1,t=task('research'+(++serial));t.status='queued';t.report=null;const turn={id:'turn'+serial,conversation_id:id,ordinal,task_id:t.id,user_message_id:'u'+serial,status:'queued',attempt:1,artifact_ref:body.artifact_ref};const message={id:turn.user_message_id,conversation_id:id,seq:value.messages.length+1,role:'user',turn_id:turn.id,content:body.content,kind:'question',artifact_ref:body.artifact_ref};value.messages.push(message);value.turns.push(turn);value.tasks.push(t);return response({message,turn,task:t},202);}
 if(path.match(/^\/api\/conversations\/[^/]+$/)){if(holdConversation&&path.endsWith('/'+holdConversation.id))return holdConversation.promise;return response(page(path.split('/')[3]));}
 if(path.match(/^\/api\/conversations\/[^/]+\/messages\?/)){const url=new URL(path,'https://fixture.invalid');return response(page(path.split('/')[3],Number(url.searchParams.get('after'))));}
 if(path==='/api/tasks')return response([task()]);
 if(path.endsWith('/workspace/versions'))return response({versions:[{revision:1},{revision:2}]});
 if(path.match(/\/workspace\/versions\/\d+$/)){if(holdVersion&&path.endsWith('/'+holdVersion.revision))return holdVersion.promise;return response(envelope(Number(path.split('/').at(-1))));}
 if(path.endsWith('/workspace'))return response(head);
 if(path.includes('/evidence/catalog'))return response({evidence:[evidence],next_offset:null});
 if(path.includes('/evidence/e1'))return response({...evidence,next_start:null,has_more:false});
 if(path.includes('/events'))return response([]);
 if(path.endsWith('/cancel')){const id=path.split('/')[3];for(const value of conversations.values())for(const turn of value.turns)if(turn.task_id===id)turn.status='cancelled';return response(task(id));}
 if(path.endsWith('/retry'))return response(task(path.split('/')[3]));
 if(path.startsWith('/api/tasks/')){const id=path.split('/')[3];return response([...conversations.values()].flatMap(v=>v.tasks).find(t=>t.id===id)||task(id));}
 throw Error('Unexpected API '+path);
};
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
async function settle(){for(let i=0;i<18;i++)await tick();}
function findButton(text,root=document){return [...root.querySelectorAll('button')].find(node=>node.textContent===text);}
function assert(condition,message){if(!condition)throw Error(message);}
async function run(name,fn){try{await fn();checks.push({name,status:'passed'});}catch(error){checks.push({name,status:'failed',message:error.message});}}
function send(text){const input=document.getElementById('conversation-input');assert(input,'followup composer missing');input.value=text;input.dispatchEvent(new Event('input'));document.getElementById('conversation-form').requestSubmit();}
"""
)

SCENARIOS = r"""
(async()=>{
 await settle();let id;
 await run('new research creates conversation and preserves structured request',async()=>{
  document.getElementById('topic').value='Check the split';document.getElementById('subquestions').value='Check budget';document.getElementById('research-form').requestSubmit(document.getElementById('start-research'));await settle();
  const row=requests.find(r=>r.path.match(/\/conversations\/[^/]+\/messages$/)&&r.method==='POST');assert(row,'new research did not create conversation message');id=row.path.split('/')[3];assert(row.body.request.topic===row.body.content&&row.body.request.structured_reading&&row.body.request.semantic_review&&row.body.request.subquestions[0]==='Check budget','research settings lost');assert(document.getElementById('conversation-form')&&!document.getElementById('conversation').hidden,'conversation composer missing');
 });
 if(id){
 await run('continuous notes are visible while internal logs stay expandable',async()=>{emit(id,'research_update',{text:'Reading the supplied methods.'});await settle();const visible=document.getElementById('conversation-timeline');assert(visible.textContent.includes('Reading the supplied methods.'),'public note missing');assert(visible.querySelector('details'),'expandable details missing');assert(!visible.querySelector('script'),'unsafe note markup');});
 await run('attempt and stream guards plus event IDs deduplicate drafts',async()=>{const e=emit(id,'report_start',{stream_id:'fresh'},null??snapshot(id).turns.at(-1),2);emit(id,'answer_delta',{stream_id:'fresh',text:'CURRENT'},snapshot(id).turns.at(-1),2);emit(id,'answer_delta',{stream_id:'old',text:'WRONG'},snapshot(id).turns.at(-1),1);emit(id,'answer_delta',{stream_id:'fresh',text:'DUPLICATE'},snapshot(id).turns.at(-1),2,e.id);await settle();const text=document.getElementById('conversation-timeline').textContent;assert(text.includes('CURRENT')&&!text.includes('WRONG')&&!text.includes('DUPLICATE'),'old attempt or duplicate overwrote draft');});
 await run('ten completed turns keep composer and formal messages',async()=>{finish(id);await settle();for(let i=2;i<=10;i++){send('Question '+i);await settle();finish(id);await settle();}assert(snapshot(id).turns.length===10,'followup not queued as new turn');assert(document.querySelectorAll('.conversation-message.user').length===10&&document.querySelectorAll('.conversation-message.assistant').length===10,'history missing or duplicated');assert(!document.getElementById('conversation-input').disabled,'completion removed composer');});
 await run('in flight questions queue with cancellation and draft retained',async()=>{send('Running question');await settle();send('Queued question');await settle();const input=document.getElementById('conversation-input');input.value='Unsent correction';input.dispatchEvent(new Event('input'));const cancel=[...document.querySelectorAll('.conversation-turn button')].filter(n=>n.textContent.includes('取消')).at(-1);assert(cancel,'queued cancellation missing');cancel.click();await settle();assert(snapshot(id).turns.at(-1).status==='cancelled','cancel targeted wrong turn');assert(document.getElementById('conversation-input').value==='Unsent correction','rerender wiped unsent input');});
 await run('selected claim binds displayed historical version and safe original text',async()=>{const view=[...document.querySelectorAll('.conversation-message.assistant button')].find(n=>n.textContent.includes('产物'));assert(view,'artifact button missing');view.click();await settle();const versions=document.querySelector('.workspace-version');head=envelope(2);versions.value='1';versions.dispatchEvent(new Event('change'));await settle();findButton('判断').click();findButton('追问这条判断').click();send('Explain this condition');await settle();const body=requests.filter(r=>r.path.endsWith('/messages')&&r.method==='POST').at(-1).body;assert(body.artifact_ref.revision===1&&body.artifact_ref.claim_id==='c0001'&&body.source_policy==='existing','selected version or claim lost');assert(!document.querySelector('#workspace script'),'unsafe claim markup');assert(!findButton('我已核对'),'historical reference became editable');});
 await run('memory changes refresh stale references without completing queued turns',async()=>{const value=snapshot(id),turn=value.turns.find(t=>t.status==='queued');assert(turn,'queued turn missing');value.messages.find(m=>m.role==='assistant').artifact_stale=true;value.tasks[0].usage.unknown_model_requests=1;emit(id,'memory_changed',{text:'Source corrected'},turn);assert(conversationCache.get(id).turns.find(t=>t.id===turn.id).status==='queued','memory change completed an unfinished turn');await settle();const text=document.getElementById('conversation-timeline').textContent;assert(text.includes('这条历史回复仍引用旧版本'),'stale reply was not refreshed');assert(text.includes('1 次请求用量未知'),'unknown usage was presented as zero');});
 await run('failed message retry reuses idempotency key and keeps input',async()=>{failMessage=true;send('Retryable question');await settle();assert(document.getElementById('conversation-input').value==='Retryable question','failed request lost draft');send('Retryable question');await settle();const rows=requests.filter(row=>row.path.endsWith('/messages')&&row.body?.content==='Retryable question');assert(rows.length===2&&rows[0].body.idempotency_key===rows[1].body.idempotency_key,'retry generated duplicate turn key');});
 await run('late artifact revision cannot replace newer requested revision',async()=>{let release;const ref=snapshot(id).messages.find(message=>message.role==='assistant').artifact_ref;holdVersion={revision:1,promise:new Promise(r=>release=r)};const first=loadConversationArtifact({...ref,revision:1});for(let i=0;i<10;i++)await tick();await loadConversationArtifact({...ref,revision:2});release(response(envelope(1)));await first;holdVersion=null;assert(document.querySelector('.workspace-version').value==='2','late old revision replaced newer displayed artifact');});
 await run('source expansion requires explicit selection',async()=>{const policy=document.getElementById('conversation-source-policy');policy.value='allow_new';policy.dispatchEvent(new Event('change'));send('Find newer evidence');await settle();assert(requests.filter(r=>r.path.endsWith('/messages')&&r.method==='POST').at(-1).body.source_policy==='allow_new','explicit source scope lost');});
 await run('stream reconnect resumes cursor and snapshot keeps existing messages',async()=>{const current=streams.filter(s=>!s.closed&&s.url.includes('/'+id+'/stream')).at(-1);assert(current,'conversation stream missing');current.onerror();await new Promise(r=>setTimeout(r,1600));await settle();const latest=streams.filter(s=>!s.closed&&s.url.includes('/'+id+'/stream')).at(-1);assert(latest!==current&&latest.url.includes('after='+snapshot(id).event_cursor),'reconnect cursor lost');assert(document.querySelectorAll('.conversation-message.assistant').length===10,'reconnect duplicated formal answers');});
 await run('late conversation response cannot overwrite new selection or its input',async()=>{let release;const other=create('other');holdConversation={id,promise:new Promise(r=>release=r)};const pending=selectConversation(id);await tick();await selectConversation(other.conversation.id);send('Other question');await settle();document.getElementById('conversation-input').value='Other draft';document.getElementById('conversation-input').dispatchEvent(new Event('input'));release(response(snapshot(id)));await pending;holdConversation=null;assert(document.getElementById('conversation-title').textContent==='Conversation other','late conversation replaced selected');assert(document.getElementById('conversation-input').value==='Other draft','switch lost draft');await run('scoped memory revoke refreshes revision on conflict',async()=>{const node=document.getElementById('conversation-memories');assert(node.textContent.includes('Chinese')&&node.textContent.includes('Use held-out data'),'scope memories missing');memoryConflict=true;findButton('撤销后续使用',node).click();await settle();assert(node.textContent.includes('版本 2'),'conflict did not refresh memory');findButton('撤销后续使用',node).click();await settle();assert(!node.textContent.includes('Chinese')&&node.textContent.includes('Use held-out data'),'revocation hid wrong memory');});await selectConversation(id);assert(document.getElementById('conversation-input').value==='','old conversation received new draft');});
 }
 await run('superseded reply stays auditable while fresh attempt drafts remain visible',async()=>{const value=create('retried');value.turns=[{id:'retry-turn',ordinal:1,task_id:'retry-task',attempt:2,status:'running'}];value.tasks=[task('retry-task')];value.messages=[{id:'retry-user',seq:1,role:'user',turn_id:'retry-turn',content:'Retry this'},{id:'old-reply',seq:2,role:'assistant',turn_id:'retry-turn',content:'OLD ANSWER',source:'superseded'}];await selectConversation('retried');emit('retried','report_start',{stream_id:'retry-current'},value.turns[0],2);emit('retried','answer_delta',{stream_id:'retry-current',text:'FRESH DRAFT'},value.turns[0],2);await settle();assert(document.querySelector('.conversation-draft')?.textContent==='FRESH DRAFT','superseded answer suppressed fresh draft');const old=document.querySelector('[data-message-id=old-reply]');assert(old?.closest('details')&&!old.closest('details').open,'superseded answer presented as current');});
 await run('acknowledgement without report keeps conversation open',async()=>{create('ack');await selectConversation('ack');send('Use the corrected condition');await settle();finish('ack',true);await settle();assert(document.getElementById('conversation-timeline').textContent.includes('Acknowledged condition.'),'no-report reply missing');assert(!document.querySelector('.conversation-message.assistant button'),'no-report reply invented artifact');send('Continue now');await settle();assert(snapshot('ack').turns.length===2,'no-report reply ended conversation');});
 await run('pagination restores all messages beyond first two hundred',async()=>{const value=create('long');value.messages=Array.from({length:205},(_,i)=>({id:'long-'+i,seq:i+1,role:i%2?'assistant':'user',turn_id:null,content:'Archived message '+i}));await selectConversation('long');assert(document.querySelectorAll('.conversation-message').length===205,'history pagination truncated');});
 await run('legacy task remains readable and explicitly continues in conversation',async()=>{selectedConversation=null;selected='t1';lastDetailVersion=null;await loadDetail();await settle();assert(document.getElementById('workspace'),'legacy workspace missing');findButton('继续此研究').click();await settle();assert(selectedConversation&&document.getElementById('conversation-timeline').textContent.includes('Bound summary'),'legacy report import missing');assert(document.getElementById('conversation-input'),'import removed composer');});
 await run('responsive page stays inside viewport',async()=>{assert(document.documentElement.scrollWidth<=window.innerWidth+1,'page overflows viewport');});
 const result=document.createElement('pre');result.id='workspace-check-result';result.textContent=JSON.stringify({checks,errors,viewport:{width:window.innerWidth,height:window.innerHeight}});document.body.replaceChildren(result);
})().catch(error=>{const result=document.createElement('pre');result.id='workspace-check-result';result.textContent=JSON.stringify({checks,errors:[...errors,error.message]});document.body.replaceChildren(result);});
"""


def check(chrome: Path = browser.CHROME, width: int = 1440) -> dict[str, Any]:
    browser.HARNESS = HARNESS
    browser.SCENARIOS = SCENARIOS
    return browser.check(chrome, width)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", type=Path, default=browser.CHROME)
    parser.add_argument("--width", type=int, default=1440)
    args = parser.parse_args()
    result = check(args.chrome, args.width)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["errors"] or any(row["status"] != "passed" for row in result["checks"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
