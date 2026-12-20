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
assert.equal(sha256,'29a38df816a1ec53e1cb9bafe57cb254f03c7507979b5550fee00f8c09457d34','counter fixture bytes changed');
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
  const {tmpdir}=require('node:os');
  const chrome=process.platform==='win32'?join(process.env.ProgramFiles,'Google','Chrome','Application','chrome.exe'):
    process.platform==='darwin'?'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome':'google-chrome';
  const start=Date.now();
  for(let trial=1;trial<=10;trial++){
    const dir=fs.mkdtempSync(join(tmpdir(),'counter-'));
    try{
      const args=['--headless','--disable-gpu','--disable-background-networking',
        '--no-first-run','--user-data-dir='+dir,'--dump-dom',pathToFileURL(path).href];
      const run=spawnSync(chrome,args,{encoding:'utf8',timeout:20000,killSignal:'SIGKILL'});
      if(run.error)throw run.error;
      assert.equal(run.status,0,'browser process failed at '+trial);
      assert(pass(run.stdout),'missing counter result at '+trial);
    }finally{
      fs.rmSync(dir,{recursive:true,force:true,maxRetries:5});
    }
  }
  console.log(JSON.stringify({mode:'headless-chrome',os:process.platform,sha256,
    trials:10,elapsedMs:Date.now()-start,status:'passed'}));
}
