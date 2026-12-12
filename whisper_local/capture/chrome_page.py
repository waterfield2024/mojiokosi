"""Self-contained, per-session Chrome picker. Serve only through TabBridge."""

PAGE = r"""<!doctype html>
<html lang="ja">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Chromeタブを録画 | Whisper</title>
<style nonce="__NONCE__">
:root{color-scheme:light dark;--bg:#f3f5f8;--ink:#182740;--muted:#52657b;--panel:white;--line:#dde3ec;--accent:#2958cd;--tint:#eaf0ff}
@media(prefers-color-scheme:dark){
:root{--bg:#101520;--ink:#eff3ff;--muted:#b4c1d8;--panel:#1a2231;--line:#313e53;--accent:#345fda;--tint:#253654}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.7 "Segoe UI","Yu Gothic UI",sans-serif;
display:grid;min-height:100svh;place-items:center;padding:24px}
main{width:min(100%,580px)}
header,footer,.controls{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header{font-size:19px;font-weight:650;letter-spacing:-.5px;margin:0 0 18px}
svg{background:var(--accent);border-radius:10px;padding:6px;color:white}
#badge{margin-left:auto;display:flex;align-items:center;gap:8px;font-size:14px;letter-spacing:0;color:var(--muted)}
#badge:before{content:'';width:9px;height:9px;background:#8996ac;border-radius:50%}
body.live #badge:before{background:#e34444;box-shadow:0 0 0 4px #e3444420}
section{padding:clamp(22px,5vw,36px);background:var(--panel);border-radius:20px;border:1px solid var(--line);box-shadow:0 12px 42px #1423430a}
h1{font-size:clamp(23px,4vw,29px);margin:0;letter-spacing:-.03em}
p{margin:8px 0 20px;color:var(--muted)}
ol{padding:0;list-style:none;counter-reset:steps;margin:24px 0}
li{display:flex;gap:12px;align-items:baseline;margin:14px 0;counter-increment:steps}
li:before{content:counter(steps);flex:none;background:var(--tint);width:26px;line-height:26px;text-align:center;border-radius:50%;font-size:14px;font-weight:bold}
.controls{border-top:1px solid var(--line);padding-top:22px}
button{font:inherit;font-weight:600;color:var(--ink);background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 20px;cursor:pointer}
button:hover{filter:brightness(.93)}button:disabled{opacity:.55;cursor:wait}
#pick,#stop{color:white;background:var(--accent);border-color:transparent;flex:1}
#stop{background:#c13440}
video{width:100%;max-height:44vh;background:#101520;border-radius:10px;margin:0 0 15px}
#notice{font-size:15px;padding:12px 16px;background:var(--tint);border-radius:10px;margin-bottom:18px}
#notice:empty,[hidden]{display:none}
footer{margin:16px 4px;font-size:14px;color:var(--muted)}
#clock{font-variant-numeric:tabular-nums;letter-spacing:.05em;font-weight:500}
@media(max-height:680px){
  body{padding:14px;font-size:15px;line-height:1.55}
  header{margin-bottom:10px}section{padding:18px 24px}h1{font-size:23px}
  p,ol,li{margin:8px 0}.controls{padding-top:12px;margin-top:12px}
  video{max-height:36vh;margin:0}footer{margin-top:10px}
}
</style>
<main>
<header><svg width="34" height="34" viewBox="0 0 24 24" fill="none" aria-hidden="true">
<path d="M3 10v4m4.5-8v12M12 2v20m4.5-15v10M21 9v6" stroke="currentColor" stroke-width="2.3" stroke-linecap="round"/>
</svg> Whisper <span id="badge">録画待ち</span><span id="clock" hidden>00:00</span></header>
<section>
<h1 id="heading">Chromeタブを録画</h1>
<p id="info">選んだタブの映像と音だけを録画し、同時に文字起こしします。マイクや他のタブの音は入りません。</p>
<ol id="guide">
<li><span>録画したい動画を別のタブで開いておきます。</span></li>
<li><span>下のボタンを押し、<b>「Chrome タブ」</b>から動画のタブを選びます。</span></li>
<li><span><b>「タブの音声も共有」</b>をオンにして「共有」を押します。録画が始まったら動画を再生してください。</span></li>
</ol>
<video id="preview" autoplay muted playsinline hidden></video>
<div role="status" id="notice"></div>
<div class="controls" id="actions">
<button id="pick">タブを選んで録画</button><button id="cancel">キャンセル</button>
<button id="stop" hidden>録画を停止して保存</button>
</div>
</section>
<footer>録画中はこのページを開いたままにしてください。データはこのPCのWhisperに送られます。</footer>
</main>
<script nonce="__NONCE__">
'use strict';
const $ = id => document.getElementById(id);
const token = location.hash.slice(1);
history.replaceState(null, '', '/');
let phase = 'idle', stream, recorder, startedAt, timer, queued = 0;
let sequence = 0, uploads = Promise.resolve(), fault = false;

async function post(path, body = '', keepalive = false) {
  const response = await fetch('/' + path, {method:'POST', body, keepalive, credentials:'omit',
    headers:{'X-Whisper-Tab':token}, signal:AbortSignal.timeout(10000)});
  if (!response.ok) throw Error('Whisperとの接続を確認してください。');
  return response.text();
}

function release() {
  if (stream) stream.getTracks().forEach(track => track.stop());
  $('preview').srcObject = null;
  $('preview').hidden = true;
  document.body.classList.remove('live');
  clearInterval(timer);
}

function done(title, text) {
  phase = 'done';
  release();
  $('badge').textContent = '終了';
  $('heading').textContent = title;
  $('info').textContent = text;
  $('notice').textContent = '';
  $('guide').hidden = $('actions').hidden = document.querySelector('footer').hidden = true;
  document.title = title + ' | Whisper';
}

function lost() {
  if (phase === 'done') return;
  if (phase === 'idle' || phase === 'picking')
    return done('録画は開始されていません', 'このページは閉じられます。録画するにはWhisperでリアルタイム開始を押してください。');
  if (recorder && recorder.state !== 'inactive') recorder.stop();
  if (phase === 'live' || phase === 'saving') post('abort', '', true).catch(() => {});
  done('録画を終了しました', 'Whisperとの接続が切れました。アプリで保存状況を確認してください。このページは閉じられます。');
}

function stop() {
  if (phase !== 'live') return;
  phase = 'saving';
  $('stop').disabled = true;
  $('stop').textContent = 'データを転送中…';
  if (recorder.state !== 'inactive') recorder.stop();
  release();
}

function enqueue(event) {
  const blob = event.data;
  if (!blob.size || phase === 'done') return;
  queued += blob.size;
  if (queued > 64 * 1024 * 1024) return lost();
  uploads = uploads.then(async () => {
    const size = 4 * 1024 * 1024;
    for (let offset = 0; offset < blob.size && phase !== 'done'; offset += size) {
      if (await post('part/' + sequence, blob.slice(offset, offset + size)) === 'stop') stop();
      sequence++;
    }
    queued -= blob.size;
  }).catch(lost);
}

async function finish() {
  stop();
  await uploads;
  if (phase === 'done') return;
  try {
    await post(fault ? 'abort' : 'finish/' + sequence);
    done(fault ? '録画が中断されました' : '録画を停止しました',
         'このページは閉じられます。MP4と文字起こしの保存状況はWhisperで確認してください。');
  } catch { lost(); }
}

function tick() {
  const sec = Math.floor((performance.now() - startedAt) / 1000);
  $('clock').textContent = [Math.floor(sec/60), sec%60].map(n => String(n).padStart(2,'0')).join(':');
}

function retry(message) {
  release();
  if (phase === 'done') return;
  phase = 'idle';
  $('pick').disabled = $('cancel').disabled = false;
  $('notice').textContent = message;
}

async function pick() {
  if (phase !== 'idle') return;
  phase = 'picking';
  $('pick').disabled = $('cancel').disabled = true;
  $('notice').textContent = '';
  const mimeType = 'video/webm;codecs=vp8,opus';
  if (!navigator.mediaDevices?.getDisplayMedia || !window.MediaRecorder || !MediaRecorder.isTypeSupported(mimeType))
    return retry('このブラウザでは録画できません。Google Chromeを更新してください。');
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({
      video:{displaySurface:'browser', frameRate:{ideal:30,max:30}, width:{max:1920}, height:{max:1080}},
      audio:{suppressLocalAudioPlayback:false, echoCancellation:false, noiseSuppression:false, autoGainControl:false},
      selfBrowserSurface:'exclude', surfaceSwitching:'exclude', monitorTypeSurfaces:'exclude', systemAudio:'exclude'
    });
  } catch {
    return retry('共有を開始できませんでした。もう一度タブを選ぶか、キャンセルしてください。');
  }
  if (phase === 'done') return release();
  const video = stream.getVideoTracks(), audio = stream.getAudioTracks();
  const settings = video[0]?.getSettings();
  if (video.length !== 1 || settings?.displaySurface !== 'browser' || video[0].readyState !== 'live')
    return retry('画面やウィンドウは録画できません。「Chrome タブ」から選び直してください。');
  if (audio.length !== 1 || audio[0].readyState !== 'live' || !audio[0].enabled)
    return retry('音声が共有されていません。「タブの音声も共有」をオンにして選び直してください。');
  try {
    recorder = new MediaRecorder(stream, {mimeType, videoBitsPerSecond:5000000, audioBitsPerSecond:160000});
  } catch { return retry('録画の準備ができません。Chromeを更新してもう一度お試しください。'); }
  phase = 'starting';
  try {
    const result = await post('start', JSON.stringify({surface:settings.displaySurface,
      videoTracks:video.length, audioTracks:audio.length, width:settings.width, height:settings.height}));
    if (result === 'stop' || phase === 'done') return done('録画を中止しました', 'このページは閉じられます。');
    phase = 'live';
    recorder.ondataavailable = enqueue;
    recorder.onstop = finish;
    recorder.onerror = () => { fault = true; stop(); };
    for (const track of stream.getTracks()) {
      if (track.readyState !== 'live') throw Error();
      track.addEventListener('ended', stop, {once:true});
    }
    recorder.start(250);
  } catch { return lost(); }
  startedAt = performance.now();
  timer = setInterval(tick, 500);
  document.body.classList.add('live');
  $('badge').textContent = '録画中';
  $('heading').textContent = '選んだタブを録画中';
  document.title = '● 録画中 | Whisper';
  $('info').textContent = '動画のタブに戻って再生してください。Chromeの「共有を停止」や、Whisperの停止ボタンでも保存できます。';
  $('guide').hidden = $('pick').hidden = $('cancel').hidden = true;
  $('clock').hidden = $('stop').hidden = $('preview').hidden = false;
  $('preview').srcObject = stream;
}

async function check() {
  if (phase === 'done' || phase === 'saving') return;
  try {
    if (await post('status') === 'stop') {
      if (phase === 'live') stop();
      else if (phase !== 'saving') done('録画を中止しました', 'このページは閉じられます。');
      return;
    }
  } catch {
    if (phase !== 'saving') lost();
    return;
  }
  setTimeout(check, 800);
}

$('pick').onclick = pick;
$('stop').onclick = stop;
$('cancel').onclick = () => {
  if (phase !== 'idle') return;
  post('cancel', '', true).catch(() => {});
  done('録画をキャンセルしました', 'このページは閉じられます。');
};
window.addEventListener('pagehide', () => {
  if (phase === 'done') return;
  const active = ['starting','live','saving'].includes(phase);
  phase = 'done';
  release();
  post(active ? 'abort' : 'cancel', '', true).catch(() => {});
});
if (token) check();
else done('このページの有効期限が切れました', 'Whisperでリアルタイム開始を押し直してください。');
</script>
</html>"""
