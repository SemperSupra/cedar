/* Fictional state only. Standalone primitive witness, not a storage adapter. */
'use strict';
const assert = require('node:assert/strict');
const { createServer } = require('node:http');
const { existsSync, mkdtempSync, rmSync } = require('node:fs');
const { join } = require('node:path');
const { tmpdir } = require('node:os');
const { spawnSync } = require('node:child_process');

// Executed inside a fresh isolated page. All state and names are fictional.
async function installToy() {
  const bytes = text => new TextEncoder().encode(text);
  async function digest(text) {
    return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes(text))),
      x => x.toString(16).padStart(2, '0')).join('');
  }
  const request = r => new Promise((resolve, reject) => {
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
  function finished(t) {
    return new Promise((resolve, reject) => {
      t.oncomplete = () => resolve('COMMITTED');
      t.onabort = () => reject(t.error || new Error('ABORTED'));
      t.onerror = () => {}; // abort handler reports terminal error.
    });
  }
  const db = await new Promise((resolve, reject) => {
    const open = indexedDB.open('fictional-state-v1', 1);
    open.onupgradeneeded = () => {
      for (const type of ['record', 'head', 'outbox']) open.result.createObjectStore(type);
    };
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
    open.onblocked = () => reject(new Error('database upgrade blocked'));
  });
  // Deliberately use synchronous callbacks/IDB request events after entering a
  // transaction; no digest await inside a live readwrite transaction.
  async function publish(record, abortAfterWrites = false) {
    if (await digest(record.text) !== record.digest) throw new Error('BAD_INPUT_DIGEST');
    const tx = db.transaction(['record','head','outbox'], 'readwrite');
    const done = finished(tx);
    const records = tx.objectStore('record'), heads = tx.objectStore('head'), outbox = tx.objectStore('outbox');
    let disposition;
    const prior = records.get(record.operation);
    prior.onsuccess = () => {
      if (prior.result) {
        if (prior.result.digest !== record.digest || prior.result.text !== record.text || prior.result.parent !== record.parent) {
          disposition = 'OPERATION_REUSED'; tx.abort(); return;
        }
        disposition = 'REPLAY'; return;
      }
      const head = heads.get('current');
      head.onsuccess = () => {
        if ((head.result ?? null) !== record.parent) { disposition = 'HEAD_MISMATCH'; tx.abort(); return; }
        records.add(record, record.operation);
        heads.put(record.operation, 'current');
        const last = outbox.add({operation:record.operation, state:'pending'}, record.operation);
        last.onsuccess = () => {
          if (abortAfterWrites) { disposition = 'INJECTED_ABORT'; tx.abort(); }
          else disposition = 'PUBLISHED';
        };
      };
    };
    try { await done; return disposition; }
    catch (error) { if (disposition) throw new Error(disposition); throw error; }
  }
  async function inspect() {
    const tx = db.transaction(['record','head','outbox'], 'readonly');
    const done = finished(tx);
    const [head, records, outbox] = await Promise.all([
      request(tx.objectStore('head').get('current')),
      request(tx.objectStore('record').getAll()),
      request(tx.objectStore('outbox').getAll())
    ]);
    await done;
    return {head:head ?? null, operations:records.map(x=>x.operation).sort(), outbox:outbox.sort((a,b)=>a.operation.localeCompare(b.operation))};
  }
  async function read(operation) {
    const tx = db.transaction('record','readonly'); const done=finished(tx);
    const record = await request(tx.objectStore('record').get(operation)); await done;
    if (!record) throw new Error('ABSENT');
    if (await digest(record.text) !== record.digest) throw new Error('CORRUPT');
    return record;
  }
  async function damageToyRecord(operation) {
    const tx = db.transaction('record','readwrite'); const done=finished(tx);
    const records=tx.objectStore('record'); const get=records.get(operation);
    get.onsuccess=()=>{ const damaged={...get.result,text:'corrupted synthetic bytes'};records.put(damaged,operation); };
    await done;
  }
  window.toy = { publish, inspect, read, damageToyRecord, close:()=>db.close(),
    make:async (operation,text,parent=null)=>({operation,text,parent,digest:await digest(text)}) };
}

async function main() {
  let playwright;
  try { playwright = require('playwright'); }
  catch { return unavailable('Playwright package absent'); }
  const version = require('playwright/package.json').version;
  const candidates = process.env.CHROMIUM_EXECUTABLE ? [process.env.CHROMIUM_EXECUTABLE] :
    [playwright.chromium.executablePath(), '/usr/lib/chromium/chromium', '/usr/bin/chromium'];
  let binary; const checks=[];
  for (const path of candidates) {
    if (!existsSync(path)) { checks.push({path, status:'ABSENT'}); continue; }
    const v=spawnSync(path,['--version'],{encoding:'utf8',timeout:5000});
    checks.push({path,status:v.status,stdout:v.stdout?.trim(),stderr:v.stderr?.trim(),error:v.error?.message});
    if(v.status===0 && /Chromium|Chrome/i.test(v.stdout || '')){binary=path;break;}
  }
  if (!binary) return unavailable('Chromium executable unavailable', {playwright:version, checks});
  const root=mkdtempSync(join(tmpdir(),'fictional-indexeddb-'));
  const server=createServer((req,res)=>{
    if(req.url!=='/') {res.writeHead(404);res.end();return;}
    res.writeHead(200,{'content-type':'text/html; charset=utf-8','cache-control':'no-store','content-security-policy':"default-src 'none'; script-src 'none'"});res.end('<!doctype html><meta charset=utf-8><title>Fictional local fixture</title>');
  });
  let context; const receipt={status:'RUNNING',node:process.version,playwright:version,binary,checks,assertions:[]};
  try {
    await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',resolve);});
    const origin=`http://127.0.0.1:${server.address().port}`;
    async function launch(){
      context=await playwright.chromium.launchPersistentContext(root,{executablePath:binary, headless:true, chromiumSandbox:true, serviceWorkers:'block'});
      await context.route('**/*',route=>new URL(route.request().url()).origin===origin ? route.continue() : route.abort());
      const page=context.pages()[0] || await context.newPage();
      await page.goto(origin+'/'); await page.evaluate(installToy); return page;
    }
    let page=await launch(); receipt.browser=await page.evaluate(()=>navigator.userAgent);
    const make=(operation,text,parent=null)=>page.evaluate(x=>toy.make(x.operation,x.text,x.parent),{operation,text,parent});
    const publish=(record,abort=false)=>page.evaluate(x=>toy.publish(x.record,x.abort),{record,abort});
    const inspect=()=>page.evaluate(()=>toy.inspect());
    const read=operation=>page.evaluate(operation=>toy.read(operation),operation);
    const state=(head,operations)=>({head,operations:operations.slice().sort(),outbox:operations.slice().sort().map(operation=>({operation,state:'pending'}))});
    assert.deepEqual(await inspect(),state(null,[])); receipt.assertions.push('empty-store');
    const a=await make('one','fictional initial'); const b=await make('two','fictional successor','one');
    assert.equal(await publish(a),'PUBLISHED'); assert.deepEqual(await inspect(),state('one',['one']));
    assert.equal(await publish(a),'REPLAY'); assert.deepEqual(await inspect(),state('one',['one'])); receipt.assertions.push('root-and-idempotent-retry');
    await assert.rejects(publish({...b,text:'tampered input'}),/BAD_INPUT_DIGEST/);
    assert.deepEqual(await inspect(),state('one',['one'])); receipt.assertions.push('invalid-bytes-no-mutation');
    await assert.rejects(publish(b,true),/INJECTED_ABORT/);
    assert.deepEqual(await inspect(),state('one',['one'])); await assert.rejects(read('two'),/ABSENT/);
    receipt.assertions.push('atomic-abort-after-all-writes');
    await page.evaluate(()=>toy.close()); await context.close(); context=null;
    page=await launch(); assert.deepEqual(await inspect(),state('one',['one'])); assert.deepEqual(await read('one'),a); receipt.assertions.push('same-profile-relaunch-old-head');
    assert.equal(await publish(b),'PUBLISHED'); assert.equal(await publish(b),'REPLAY'); assert.deepEqual(await inspect(),state('two',['one','two'])); receipt.assertions.push('relaunch-retry-and-pending-only');
    await page.evaluate(()=>toy.close()); await context.close(); context=null;
    page=await launch(); assert.deepEqual(await read('two'),b); assert.deepEqual(await inspect(),state('two',['one','two'])); receipt.assertions.push('second-relaunch-new-head');
    await page.evaluate(()=>toy.damageToyRecord('two')); await assert.rejects(read('two'),/CORRUPT/);
    receipt.assertions.push('stored-corruption-distinguished-from-absence');
    receipt.status='PASS'; console.log(JSON.stringify(receipt));
    return 0;
  } catch(error) {
    receipt.status='FAIL';receipt.error=String(error.message||error);console.log(JSON.stringify(receipt));return 1;
  } finally {
    if(context) await context.close().catch(()=>{});
    await new Promise(resolve=>server.close(resolve)); rmSync(root,{recursive:true,force:true});
  }
  function unavailable(reason, extra={}) { console.log(JSON.stringify({status:'NOT_RUN', reason, node:process.version,...extra}));return 77; }
}
main().then(status=>{process.exitCode=status;}).catch(error=>{console.error(error);process.exitCode=1;});
