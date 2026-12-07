// Exercise the DevTools call that timed out and record the actual WebGL renderer.
import {spawn} from 'node:child_process';
import {mkdtemp, readFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';

const profile = await mkdtemp(join(tmpdir(), 'angle-ci-chrome-'));
const chrome = spawn('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', [
  '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run',
  '--no-default-browser-check', '--use-angle=metal', 'about:blank'
], {stdio: 'ignore'});
try {
  let port;
  for (let i = 0; i < 100 && !port; ++i) {
    try { port = (await readFile(join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0]; }
    catch { await delay(150); }
  }
  if (!port) throw Error('Chrome did not expose DevTools');
  const pages = await (await fetch('http://localhost:' + port + '/json/list')).json();
  const ws = new WebSocket(pages.find(p => p.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve,reject) => {ws.onopen = resolve; ws.onerror = reject;});
  const pending = new Map();
  ws.onmessage = ({data}) => {
    const msg = JSON.parse(data);
    if (pending.has(msg.id)) pending.get(msg.id)(msg);
  };
  let nextId = 0;
  async function call(method, params = {}) {
    const id = ++nextId;
    const response = new Promise((resolve,reject) => {
      const timer = setTimeout(() => reject(Error(method + ' timed out')), 10000);
      pending.set(id, msg => {clearTimeout(timer); resolve(msg);});
    });
    try {
      ws.send(JSON.stringify({id,method,params}));
      const msg = await response;
      if (msg.error) throw Error(JSON.stringify(msg.error));
      return msg.result;
    } finally {pending.delete(id);}
  }
  await call('Page.enable');
  await call('Runtime.enable');
  for (let i=0; i<10; i++) {
    const {identifier} = await call('Page.addScriptToEvaluateOnNewDocument', {source:'globalThis.ciProbe = ' + i});
    await call('Page.navigate', {url:'data:text/html;charset=utf-8,' + encodeURIComponent('<title>probe' + i + '</title>')});
    let loaded = false;
    for (let j=0; j<50; j++) {
      const r = await call('Runtime.evaluate',{expression:'window.ciProbe'});
      if (r.result.value === i) {loaded=true; break;}
      await delay(100);
    }
    if (!loaded) throw Error('Navigation did not commit');
    const r = await call('Runtime.evaluate', {returnByValue:true, expression:`
      (() => {const gl = document.createElement('canvas').getContext('webgl2');
        if (!gl) return {context:false};
        const dbg=gl.getExtension('WEBGL_debug_renderer_info');
        return {context:true, renderer:dbg && gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL),
          multiDraw:!!gl.getExtension('WEBGL_multi_draw')};})()`});
    if (r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails));
    console.log('Installed Chrome, navigation', i+1, r.result.value);
    await call('Page.removeScriptToEvaluateOnNewDocument',{identifier});
  }
  ws.close();
} finally {chrome.kill();}
