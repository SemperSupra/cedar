'use strict';
const fs=require('node:fs');
const {join}=require('node:path');
const {pathToFileURL}=require('node:url');
const {createHash}=require('node:crypto');
const {spawnSync}=require('node:child_process');
const assert=require('node:assert/strict');
const path=join(__dirname,'fixture.html');
const fixture=fs.readFileSync(path,'utf8');
const sha256=createHash('sha256').update(fixture).digest('hex');
const pass=html=>html.includes('<output id="result">counter-pass</output>');
assert(!pass(fixture));
if(process.argv[2]==='--unit'){
  const output={};
  const document={getElementById:id=>id==='result'?output:{appendChild(){}},
    createElement:()=>({click(){this.onclick()}})};
  const script=fixture.match(/<script>([\s\S]+)<\/script>/)[1];
  const run=source=>require('node:vm').runInNewContext(source,{document},{timeout:2000});
  run(script);
  assert.equal(output.textContent,'counter-pass');
  assert.throws(()=>run(script.replace('++state.count','state.count')),/restore/);
  assert.throws(()=>run(script.replace('state.count<0','false')),/negative/);
  console.log(JSON.stringify({mode:'logic-only',cases:3,sha256}));
}else{
  const args=['--headless','--disable-gpu','--disable-background-networking',
    '--no-first-run','--dump-dom',pathToFileURL(path).href];
  const run=spawnSync('google-chrome',args,{encoding:'utf8',timeout:20000,killSignal:'SIGKILL'});
  if(run.error)throw run.error;
  assert.equal(run.status,0,'browser process failed');
  assert(pass(run.stdout),'missing counter result');
  console.log(JSON.stringify({mode:'headless-chrome',sha256,status:'passed'}));
}
