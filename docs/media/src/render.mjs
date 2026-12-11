// Render local generated SVGs with Chromium's DevTools protocol.
// Node 22+. CHROMIUM selects a trusted local executable.
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {readFileSync, writeFileSync, mkdtempSync} from 'node:fs';
import {rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join, resolve, dirname} from 'node:path';
import {pathToFileURL} from 'node:url';

const [input, mode, output, ...times] = process.argv.slice(2);
if (!input || !output || !['stills', 'reduced', 'video'].includes(mode) || !process.env.CHROMIUM) {
  throw new Error('Use CHROMIUM=/trusted/chromium node render.mjs input.svg stills prefix seconds... (or reduced output.png; video output.webm fps seconds with FFMPEG set)');
}
const workspace = mkdtempSync(join(tmpdir(), 'afterstate-render-'));
const browser = spawn(process.env.CHROMIUM, ['--headless', '--no-sandbox', '--disable-gpu',
  '--remote-debugging-port=0', `--user-data-dir=${join(workspace, 'profile')}`, 'about:blank'],
  {stdio: ['ignore', 'ignore', 'pipe']});
let socket, encoder;
try {
  const browserEndpoint = await new Promise((accept, reject) => {
    let logs = '';
    const deadline = setTimeout(() => reject(new Error('Chromium startup timed out')), 15000);
    browser.on('error', reject);
    browser.stderr.on('data', chunk => {
      logs += chunk.toString();
      const match = logs.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (match) {clearTimeout(deadline); accept(match[1]);}
    });
  });
  const address = new URL(browserEndpoint);
  const targets = await (await fetch(`http://${address.host}/json/list`)).json();
  socket = new WebSocket(targets.find(target => target.type === 'page').webSocketDebuggerUrl);
  await new Promise((accept, reject) => {
    socket.addEventListener('open', accept, {once: true});
    socket.addEventListener('error', reject, {once: true});
  });
  let sequence = 0;
  const pending = new Map();
  socket.addEventListener('message', event => {
    const response = JSON.parse(event.data);
    const operation = pending.get(response.id);
    if (operation) {
      clearTimeout(operation.timer);
      pending.delete(response.id);
      response.error ? operation.reject(new Error(JSON.stringify(response.error))) : operation.accept(response.result);
    }
  });
  const call = (method, params = {}) => new Promise((accept, reject) => {
    const id = ++sequence;
    const timer = setTimeout(() => {pending.delete(id); reject(new Error(`${method} timed out`));}, 15000);
    pending.set(id, {accept, reject, timer});
    socket.send(JSON.stringify({id, method, params}));
  });
  await call('Page.enable');
  await call('Emulation.setDeviceMetricsOverride', {width: 1280, height: 720, deviceScaleFactor: 1, mobile: false});
  if (mode === 'reduced') await call('Emulation.setEmulatedMedia', {
    features: [{name: 'prefers-reduced-motion', value: 'reduce'}]});
  const html = join(workspace, 'frame.html');
  writeFileSync(html, '<!doctype html><html><body style="margin:0;background:#0a1423;overflow:hidden">' + readFileSync(resolve(input), 'utf8').replace('<svg ', '<svg style="display:block" ') + '</body></html>');
  await call('Page.navigate', {url: pathToFileURL(html).href});
  await new Promise(accept => setTimeout(accept, 400));
  let frames = mode === 'reduced' ? [null] : times.map(Number);
  let encoded;
  if (mode === 'video') {
    const fps = Number(times[0] ?? 24);
    const seconds = Number(times[1] ?? JSON.parse(readFileSync(join(dirname(resolve(input)), 'timeline.json'), 'utf8')).duration_seconds);
    if (!process.env.FFMPEG || !Number.isInteger(fps) || fps < 1 || fps > 60 || seconds < 1 || seconds > 120) throw new Error('Invalid video settings');
    encoder = spawn(process.env.FFMPEG, ['-y', '-f', 'image2pipe', '-vcodec', 'mjpeg', '-r', String(fps), '-i', 'pipe:0', '-an', '-c:v', 'libvpx-vp9', '-crf', '32', '-b:v', '0', '-pix_fmt', 'yuv420p', output], {stdio:['pipe','ignore','inherit']});
    encoded = once(encoder, 'exit');
    frames = Array.from({length:Math.ceil(seconds*fps)}, (_,i)=>i/fps);
  }
  if (!frames.length || frames.some(t => t !== null && (!Number.isFinite(t) || t < 0))) throw new Error('Provide nonnegative frame times');
  for (const t of frames) {
    if (t !== null) await call('Runtime.evaluate', {
      expression: `document.getAnimations().forEach(a=>{a.pause();a.currentTime=${t * 1000}})`,
      returnByValue: true});
    const shot = await call('Page.captureScreenshot', {format: encoder ? 'jpeg' : 'png', quality: encoder ? 92 : undefined, clip: {x: 0, y: 0, width: 1280, height: 720, scale: 1}});
    const bytes = Buffer.from(shot.data, 'base64');
    if (encoder) {if(encoder.exitCode !== null) throw new Error('Video encoder exited'); if (!encoder.stdin.write(bytes)) await Promise.race([once(encoder.stdin, 'drain'), encoded.then(()=>{throw new Error('Video encoder exited before drain')})]);}
    else writeFileSync(mode === 'reduced' ? output : `${output}-${t}.png`, bytes);
  }
  if (encoder) {encoder.stdin.end(); const [code] = await encoded; if(code !== 0) throw new Error('Video encoding failed');}
  const check = await call('Runtime.evaluate', {
    expression: `JSON.stringify([...document.querySelectorAll('text')].filter(t=>{const b=t.getBoundingClientRect();return b.width>0&&b.height>0&&(b.left<0||b.top<0||b.right>1280||b.bottom>720)}).map(t=>t.textContent))`, returnByValue:true});
  if (JSON.parse(check.result.value).length) throw new Error(`Text outside viewBox: ${check.result.value}`);
} finally {
  socket?.close();
  if (encoder && encoder.exitCode === null) encoder.kill('SIGKILL');
  browser.kill('SIGKILL');
  await new Promise(accept => browser.exitCode !== null || browser.signalCode !== null ? accept() : browser.once('exit', accept));
  // Chromium helpers can briefly retain profile files after the parent exits.
  await rm(workspace, {recursive:true, force:true, maxRetries:5, retryDelay:100});
}
