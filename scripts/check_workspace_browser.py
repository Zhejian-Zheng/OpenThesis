"""Exercise the real native web UI with isolated browser/API fixtures, no live services."""
# ruff: noqa: E501
# Embedded JavaScript fixtures preserve browser syntax; Python is formatted normally.

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from websockets.sync.client import connect

WEB = Path(__file__).resolve().parents[1] / "src/openthesis/web"
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

HARNESS = r"""
const requests=[], checks=[], errors=[];
window.addEventListener('error', event=>errors.push(event.message));
const claim={id:'c0001',claim_index:0,statement:'A <script>literal</script> result',kind:'author_result',evidence_ids:['e1'],supporting_quotes:['quoted result'],citations:[{evidence_id:'e1',start:0,end:13}],limitations:'Only this setting',review_status:'unreviewed',review_required:false};
const report={summary:'Bound summary',coverage:'limited',claims:[claim],limitations:['Appendix unavailable'],open_questions:['Check the split']};
const evidence={id:'e1',evidence_id:'e1',paper_id:'p1',title:'Frozen paper',page:2,text:'quoted result on held out data',source_url:'https://example.org/paper.pdf',source_kind:'pdf',pdf_available:true};
const field={status:'present',claim_ids:['c0001'],reason:''};
function envelope(revision=1){return {task_id:'t1',revision,parent_revision:revision>1?revision-1:null,payload_hash:'hash'+revision,created_at:'2026-12-01T10:00:00Z',reason:'research',payload:{report,evidence:[evidence],claims:[{...claim}],readcards:[{id:'card:p1',paper_id:'p1',title:'Frozen paper',contribution:field,problem:{status:'not_extracted',claim_ids:[],reason:'Not read'},method:field,results:field,limitations:{status:'unavailable',claim_ids:[],reason:'Appendix unavailable'},claim_ids:['c0001'],review_required:revision>1}],experiments:[{id:'exp1',paper_id:'p1',fields:{dataset:field,split:{status:'not_extracted',claim_ids:[],reason:'Split not extracted'}},claim_ids:['c0001'],review_required:false}],comparisons:[{id:'cmp1',question:'Can methods be ranked?',experiment_ids:['exp1'],required_conditions:['split'],condition_checks:[{field:'split',status:'unknown',claim_ids:[],reason:'Split not extracted'}],judgement:'insufficient_information',reason:'Missing split',claim_ids:['c0001'],ranking_claim_ids:[],review_required:revision>1}],reviews:[],plan:{subquestions:['Check split'],gaps:['Missing appendix']},semantic_review:{status:'assessed',reviewer_kind:'model',assessments:[{claim_index:0,label:'uncertain',rationale:'Needs context',evidence_ids:['e1']}]}}};}
let head=envelope(),missing=false,conflict=false,holdWorkspace=null,retrying=false;
let topic={id:'topic1',title:'My topic',description:'Research notes',items:[],item_count:0};
function task(id='t1'){return {id,status:retrying?'queued':'completed',updated_at:'v1',request:{topic:id==='t1'?'Workspace task':'Other task',max_tool_calls:6,max_turns:4},usage:{tool_calls:2,model_requests:1,total_tokens:100},attempts:1,report:retrying?null:report};}
function response(body,status=200){return {ok:status>=200&&status<300,status,json:async()=>body};}
window.fetch=async(path,options={})=>{
 const body=options.body?JSON.parse(options.body):null;requests.push({path,method:options.method||'GET',body});
 if(path==='/health')return response({mode:'demo',cloud_knowledge_available:false});
 if(path==='/api/memories')return response([]);
 if(path==='/api/tasks'&&options.method==='POST')return response(task('created'));
 if(path==='/api/tasks')return response([task(),task('t2')]);
 if(path==='/api/topics'&&options.method==='POST')return response(topic);
 if(path==='/api/topics')return response({topics:[topic]});
 if(path==='/api/topics/topic1/items') {topic={...topic,items:[{task_id:body.task_id,revision:body.revision,head_revision:head.revision,stale:body.revision<head.revision,payload_hash:'hash'+body.revision}],item_count:1};return response(topic);}
 if(path==='/api/topics/topic1')return response(topic);
 if(path.endsWith('/workspace/versions'))return response({versions:Array.from({length:head.revision},(_,i)=>({...envelope(head.revision-i),payload:undefined}))});
 if(path.endsWith('/workspace/versions/1'))return response(envelope(1));
 if(path.endsWith('/workspace/review')){if(conflict){conflict=false;head=envelope(2);return response({detail:'Revision conflict'},409);}head=envelope(2);head.payload.claims[0].review_status=body.decision;head.payload.reviews=[{...body,revision:2,created_at:'2026-12-01T10:01:00Z'}];return response(head);}
 if(path.endsWith('/workspace/followups'))return response({task:task('child'),parent_task_id:'t1',parent_revision:body.expected_revision,claim_id:body.claim_id,source_scope:'frozen',budget:body});
 if(path.endsWith('/workspace')){if(holdWorkspace)return holdWorkspace;if(missing)return response({detail:'No workspace'},404);return response(head);}
 if(path.includes('/evidence/catalog'))return response({evidence:[evidence],next_offset:null});
 if(path.includes('/evidence/e1'))return response({...evidence,text:evidence.text,next_start:null,has_more:false});
 if(path.includes('/events'))return response([]);
 if(path.startsWith('/api/tasks/'))return response(task(path.split('/')[3]));
 throw Error('Unexpected API '+path);
};
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
async function settle(){for(let i=0;i<12;i++)await tick();}
function findButton(text,root=document){return [...root.querySelectorAll('button')].find(node=>node.textContent===text);}
function assert(condition,message){if(!condition)throw Error(message);}
async function run(name,fn){try{await fn();checks.push({name,status:'passed'});}catch(error){checks.push({name,status:'failed',message:error.message});}}
"""

SCENARIOS = r"""
(async()=>{
 await settle();
 await run('structured reading request and subquestions',async()=>{
  document.getElementById('topic').value='Compare settings';
  const sub=document.getElementById('subquestions');assert(sub,'optional subquestion input missing');sub.value='Check split\nCheck budget';
  document.getElementById('research-form').requestSubmit(document.getElementById('start-research'));await settle();
  const body=requests.find(row=>row.path==='/api/tasks'&&row.method==='POST')?.body;
  assert(body?.structured_reading===true&&body?.semantic_review===true,'new task must request structured/model review');
  assert(body.subquestions.join('|')==='Check split|Check budget','subquestions lost');
 });
 selected='t1';lastDetailVersion=null;await loadDetail();await settle();
 await run('reading cards, missing conditions and safe text',async()=>{
  assert(findButton('阅读卡'),'reading view missing');assert(document.getElementById('workspace').textContent.includes('Frozen paper'),'paper missing');
  assert(!document.querySelector('#workspace script'),'claim rendered as executable markup');
  findButton('实验条件').click();assert(document.getElementById('workspace').textContent.includes('Split not extracted'),'missing condition must remain visible');
  findButton('判断').click();const content=document.getElementById('workspace').textContent;
  assert(content.includes('信息不足')&&content.includes('模型语义提示')&&content.includes('尚未人工核对'),'comparison/model/human statuses conflated');
  findButton('回到原文').click();await settle();assert(document.getElementById('e-e1').open,'claim source did not open original evidence');
 });
 await run('explicit human review identity scope and revision',async()=>{
  findButton('我已核对').click();const form=document.querySelector('.review-form');assert(form,'review form missing');
  form.querySelector('[name=reviewer]').value='Reviewer A';form.querySelector('[name=checked_scope]').value='Page 2 only';form.querySelector('[name=reason]').value='Verified result and conditions';
  form.requestSubmit();await settle();const body=requests.filter(row=>row.path.endsWith('/workspace/review')).at(-1)?.body;
  assert(body?.reviewer==='Reviewer A'&&body.checked_scope==='Page 2 only'&&body.reason==='Verified result and conditions'&&body.expected_revision===1&&body.decision==='approved','explicit review contract lost');
  assert(document.getElementById('workspace').textContent.includes('需复核'),'dependent changes must display stale status');
 });
 await run('historical version fixed topic reuse',async()=>{
  const versions=document.querySelector('.workspace-version');assert(versions,'version control missing');versions.value='1';versions.dispatchEvent(new Event('change'));await settle();
  assert(!findButton('我已核对'),'historical version must be read only');
  findButton('加入专题').click();await settle();const form=document.querySelector('.topic-add-form');assert(form,'topic selection missing');form.querySelector('[name=topic_id]').value='topic1';form.requestSubmit();await settle();
  const body=requests.filter(row=>row.path.endsWith('/items')).at(-1)?.body;assert(body?.task_id==='t1'&&body.revision===1,'topic must pin displayed revision');
  assert(document.getElementById('workspace').textContent.includes('依据已更新'),'stale topic item missing');
 });
 await run('frozen followup explicit fresh budget',async()=>{
  lastDetailVersion=null;await loadDetail();findButton('判断').click();findButton('补查证据').click();
  const form=document.querySelector('.followup-form');assert(form,'followup form missing');form.querySelector('[name=question]').value='Check held out split';form.requestSubmit();await settle();
  const body=requests.filter(row=>row.path.endsWith('/workspace/followups')).at(-1)?.body;
  assert(body?.allow_new_sources===false&&body.expected_revision===2&&body.max_turns===4&&body.max_tool_calls===6&&body.timeout_seconds===120,'frozen scope or new budget missing');
 });
 await run('conflict refreshes head with actionable message',async()=>{
  selected='t1';lastDetailVersion=null;head=envelope(1);await loadDetail();findButton('判断').click();findButton('我已核对').click();
  const form=document.querySelector('.review-form');form.querySelector('[name=reviewer]').value='A';form.querySelector('[name=checked_scope]').value='Page 2';form.querySelector('[name=reason]').value='Verified';conflict=true;form.requestSubmit();await settle();
  assert(document.getElementById('error').textContent.includes('版本'),'conflict must explain version refresh');assert(document.getElementById('workspace').textContent.includes('版本 2'),'conflict did not refresh head');
 });
 await run('late workspace never overwrites selected task',async()=>{
  let release;holdWorkspace=new Promise(resolve=>release=resolve);selected='t1';lastDetailVersion=null;const pending=loadDetail();await tick();selected='t2';holdWorkspace=null;lastDetailVersion=null;await loadDetail();release(response(envelope(1)));await pending;
  assert(document.querySelector('#detail > h2').textContent==='Other task','late response rendered wrong task');
 });
 await run('legacy report fallback and honest abstention',async()=>{
  missing=true;selected='t1';lastDetailVersion=null;await loadDetail();assert(document.getElementById('detail').textContent.includes('Bound summary'),'legacy report fallback failed');
  report.decision='insufficient_evidence';report.abstention_reason='Appendix is unavailable';report.claims=[];report.summary='OLD WRONG SUMMARY';lastDetailVersion=null;await loadDetail();
  const content=document.getElementById('detail').textContent;assert(content.includes('证据不足')&&content.includes('Appendix is unavailable')&&!content.includes('OLD WRONG SUMMARY'),'abstention displayed invalid summary');
 });
 await run('retry preserves published version with separate draft',async()=>{
  missing=false;retrying=true;lastDetailVersion=null;await loadDetail();await settle();
  assert(document.getElementById('workspace')&&document.getElementById('draft-text'),'retry hid published workspace or draft');
  assert(!findButton('我已核对'),'active retry must not accept review');
  assert(document.querySelector('a.download').href.includes('revision=2'),'export must pin published version');
  retrying=false;
 });
 await run('responsive layout contains page overflow',async()=>{
  assert(document.documentElement.scrollWidth<=window.innerWidth+1,'page overflows viewport');
  assert(document.querySelector('.condition-scroll')===null||getComputedStyle(document.querySelector('.condition-scroll')).overflowX==='auto','table scroll container missing');
 });
 assert(!errors.length,errors.join(';'));
 const result=document.createElement('pre');result.id='workspace-check-result';result.textContent=JSON.stringify({checks,errors,viewport:{width:window.innerWidth,height:window.innerHeight}});document.body.replaceChildren(result);
})().catch(error=>{const result=document.createElement('pre');result.id='workspace-check-result';result.textContent=JSON.stringify({checks,errors:[...errors,error.message]});document.body.replaceChildren(result);});
"""


def check(chrome: Path = CHROME, width: int = 1440) -> dict[str, Any]:
    page = (WEB / "index.html").read_text()
    page = re.sub(r'<script defer src="/assets/app.js"></script>', "", page)
    page = re.sub(
        r'<link rel="stylesheet" href="/assets/style.css">',
        lambda _: "<style>" + (WEB / "style.css").read_text() + "</style>",
        page,
    )
    source = (WEB / "app.js").read_text().replace("</script", "<\\/script")
    page = page.replace(
        "</body>",
        f"<script>{HARNESS.replace(chr(60) + chr(47) + 'script', chr(60) + chr(92) + chr(47) + 'script')}</script><script>{source}</script><script>{SCENARIOS}</script></body>",
    )
    with tempfile.TemporaryDirectory(prefix="openthesis-web-") as directory:
        target = Path(directory) / "check.html"
        target.write_text(page)
        process = subprocess.Popen(
            [
                str(chrome),
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                f"--user-data-dir={directory}/profile",
                "--remote-debugging-port=0",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            port_file = Path(directory) / "profile/DevToolsActivePort"
            deadline = time.monotonic() + 30
            while not port_file.exists():
                if process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("Isolated Chrome did not start")
                time.sleep(0.05)
            port, endpoint = port_file.read_text().splitlines()[:2]
            with connect(
                f"ws://127.0.0.1:{port}{endpoint}", open_timeout=5, proxy=None
            ) as connection:
                sequence = 0

                def call(
                    method: str, params: dict[str, Any], session: str | None = None
                ) -> dict[str, Any]:
                    nonlocal sequence
                    sequence += 1
                    message: dict[str, Any] = {"id": sequence, "method": method, "params": params}
                    if session:
                        message["sessionId"] = session
                    connection.send(json.dumps(message))
                    while True:
                        result = json.loads(connection.recv(timeout=5))
                        if result.get("id") == sequence:
                            if "error" in result:
                                raise RuntimeError(f"Browser operation failed: {method}")
                            return result["result"]

                target_id = call("Target.createTarget", {"url": "about:blank"})["targetId"]
                session = call("Target.attachToTarget", {"targetId": target_id, "flatten": True})[
                    "sessionId"
                ]
                call(
                    "Emulation.setDeviceMetricsOverride",
                    {"width": width, "height": 1000, "deviceScaleFactor": 1, "mobile": False},
                    session,
                )
                call("Page.navigate", {"url": target.as_uri()}, session)
                while time.monotonic() < deadline:
                    value = call(
                        "Runtime.evaluate",
                        {
                            "expression": "document.getElementById('workspace-check-result')?.textContent",
                            "returnByValue": True,
                        },
                        session,
                    )["result"].get("value")
                    if value:
                        result = json.loads(value)
                        assert result["viewport"]["width"] == width
                        return result
                    time.sleep(0.05)
                raise RuntimeError("Browser scenarios did not finish")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chrome", type=Path, default=CHROME)
    parser.add_argument("--width", type=int, default=1440)
    args = parser.parse_args()
    result = check(args.chrome, args.width)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["errors"] or any(row["status"] != "passed" for row in result["checks"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
