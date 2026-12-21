/**
 * Render crisp 1280x720 demo title / algorithm / adapter / timings / export /
 * closing cards (and the mobile framing background) with installed Chromium.
 * Called by scripts/build_demo_video.py; no external assets or downloads.
 *
 * Usage: node frontend/qa/render_demo_cards.cjs [output_dir]
 */
const fs = require('node:fs');
const path = require('node:path');
const launchBrowser = require('./browser.cjs');

const src = path.resolve(__dirname, '../..');
const outDir = process.argv[2] ? path.resolve(process.argv[2]) : path.join(src, 'eval_results', 'demo_video', 'cards');

const baseCss = `
  *{box-sizing:border-box}
  html,body{margin:0;width:1280px;height:720px;overflow:hidden;background:#101417;color:#edf1f4;
    font-family:"Segoe UI",system-ui,-apple-system,sans-serif;-webkit-font-smoothing:antialiased}
  .card{position:relative;width:1280px;height:720px;padding:52px 64px 44px;overflow:hidden;
    background:radial-gradient(circle at 90% 8%,rgba(89,128,166,.26),transparent 46%),
               radial-gradient(circle at 4% 96%,rgba(255,159,28,.09),transparent 42%),#101417}
  .grid{position:absolute;inset:0;pointer-events:none;
    background-image:linear-gradient(rgba(255,255,255,.035) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.035) 1px,transparent 1px);
    background-size:40px 40px;mask-image:linear-gradient(to bottom,rgba(0,0,0,.9),rgba(0,0,0,.35))}
  .corner{position:absolute;width:18px;height:18px;border-color:#7fa4c9;border-style:solid;opacity:.8}
  .tl{top:22px;left:22px;border-width:2px 0 0 2px}.tr{top:22px;right:22px;border-width:2px 2px 0 0}
  .bl{bottom:22px;left:22px;border-width:0 0 2px 2px}.br{bottom:22px;right:22px;border-width:0 2px 2px 0}
  .content{position:relative;z-index:2;height:100%;display:flex;flex-direction:column}
  .eyebrow{font-size:15px;letter-spacing:.24em;text-transform:uppercase;color:#8eb2d4;font-weight:700}
  h1{font-family:"Bahnschrift","Arial Narrow","Segoe UI",sans-serif;font-weight:700;font-size:76px;line-height:.96;margin:10px 0 0;letter-spacing:-.5px}
  h2{font-family:"Bahnschrift","Arial Narrow","Segoe UI",sans-serif;font-weight:700;font-size:46px;line-height:1.02;margin:8px 0 0;letter-spacing:-.2px}
  .sub{color:#b9c4cc;font-size:19px;line-height:1.42;margin-top:10px;max-width:1120px}
  .accent{color:#ffb703}.blue{color:#9ec5e8}.muted{color:#93a0a9}.green{color:#7bd3a2}.red{color:#f3978d}
  .pillrow{display:flex;gap:12px;flex-wrap:wrap;margin-top:20px}
  .pill{border:1px solid rgba(158,197,232,.42);background:rgba(89,128,166,.16);border-radius:999px;padding:9px 16px;font-size:16px;color:#dce9f3}
  .foot{margin-top:auto;display:flex;justify-content:space-between;align-items:flex-end;gap:20px;color:#9eabb4;font-size:15px;line-height:1.45}
  .rule{height:1px;background:linear-gradient(90deg,rgba(158,197,232,.5),rgba(158,197,232,.08));margin:16px 0}
  .mono{font-family:"Cascadia Mono","Consolas",monospace}
  .tag{display:inline-flex;align-items:center;gap:8px;font-size:12.5px;font-weight:700;letter-spacing:.14em;text-transform:uppercase;padding:5px 10px;border-radius:4px}
  .tag.gpu{background:rgba(89,128,166,.26);color:#b8d7f2;border:1px solid rgba(137,179,215,.4)}
  .tag.api{background:rgba(255,183,3,.13);color:#ffd166;border:1px solid rgba(255,183,3,.36)}
  .tag.ok{background:rgba(90,180,130,.15);color:#8ee3b5;border:1px solid rgba(90,180,130,.36)}
`;

const titleCard = `
<div class="card"><div class="grid"></div><span class="corner tl"></span><span class="corner tr"></span><span class="corner bl"></span><span class="corner br"></span>
<div class="content">
  <div class="eyebrow">DSD · VLM Annotate · December 2026</div>
  <h1 style="margin-top:78px;font-size:112px">VLM Annotate</h1>
  <div style="display:flex;align-items:center;gap:22px;margin-top:8px">
    <h2 style="margin:0;font-size:44px;color:#9ec5e8">End-to-End Walkthrough</h2>
    <div style="height:34px;width:1px;background:rgba(158,197,232,.45)"></div>
    <div class="muted" style="font-size:20px">subtitled demo · 4–5 minutes</div>
  </div>
  <p class="sub" style="margin-top:22px;font-size:22px;max-width:940px">From a natural-language prompt to a <strong style="color:#edf1f4">frame-accurate temporal clip</strong>: real VLM proposal, human verification, independent review and privacy-safe dataset exports.</p>
  <div class="pillrow" style="margin-top:30px">
    <span class="pill">Local <strong>VideoJev-4B</strong> · on-prem GPU</span>
    <span class="pill">Cloud <strong>Gemini 3.5-flash-lite</strong> · audited fallback</span>
    <span class="pill">Admin <strong>Benchmarks</strong> &amp; plug-and-play contract</span>
    <span class="pill">OpenLABEL · ActivityNet · THUMOS</span>
  </div>
  <div class="foot"><span>Algorithm-first: ~35–40% of runtime on the AI pipeline, adapters and measured KPIs</span><span class="mono">main · feat/post-beta-rc1 merged release</span></div>
</div></div>`;

const step = (n, title, body, tone = '') => `<div class="step ${tone}">
  <div class="stepnum">${n}</div><div class="steptitle">${title}</div><div class="stepbody">${body}</div></div>`;
const pipelineCard = `
<style>
  .flow{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;margin-top:20px}
  .step{position:relative;border:1px solid rgba(158,197,232,.26);background:linear-gradient(160deg,rgba(89,128,166,.17),rgba(20,24,28,.72));padding:16px 18px 15px;border-radius:6px;min-height:150px}
  .step.gpu{border-color:rgba(137,179,215,.56)} .step.api{border-color:rgba(255,183,3,.42)}
  .stepnum{position:absolute;top:14px;right:16px;font-family:"Bahnschrift","Arial Narrow",sans-serif;font-size:34px;line-height:1;color:rgba(158,197,232,.34);font-weight:700}
  .steptitle{font-family:"Bahnschrift","Arial Narrow",sans-serif;font-size:23px;font-weight:700;letter-spacing:.01em;color:#f2f6f9;padding-right:34px}
  .stepbody{font-size:14.5px;line-height:1.46;color:#b8c5ce;margin-top:7px}
  .stepbody code{font-family:"Cascadia Mono","Consolas",monospace;font-size:13px;color:#ffd166;background:rgba(255,183,3,.09);padding:1px 5px;border-radius:3px}
  .formula{margin-top:16px;border-left:3px solid #7fa4c9;padding:10px 16px;background:rgba(89,128,166,.12);font-size:16px;color:#dbe8f2;line-height:1.45}
  .score{display:flex;gap:9px;flex-wrap:wrap;margin-top:13px}
  .score span{font-family:"Cascadia Mono","Consolas",monospace;font-size:12.5px;border:1px solid rgba(158,197,232,.24);border-radius:4px;padding:4px 8px;color:#c5d5e1;background:rgba(20,24,28,.55)}
</style>
<div class="card"><div class="grid"></div><span class="corner tl"></span><span class="corner tr"></span><span class="corner bl"></span><span class="corner br"></span>
<div class="content">
  <div class="eyebrow">Algorithm · the VLM pipeline</div>
  <h2>Inside the VLM pipeline</h2>
  <div class="sub" style="font-size:18px">One prompt + one long video → temporal candidates → frame-accurate clips. Windows overlap so no event is cut at a boundary; the same contract serves local curves and cloud JSON.</div>
  <div class="flow">
    ${step('1', '<span class="blue">Window the video</span>', '30 s sliding windows, 20 s stride, merged onto a <code>0.5 s</code> score grid for the full duration.')}
    ${step('2', '<span class="blue">Sample frames</span>', 'Configurable coarse / refine sampling: baseline <code>0.5→1 fps</code>, improved <code>1→2 fps</code>; 16/32 → 32/64 frames.')}
    ${step('3', '<span class="blue">Score with a VLM</span>', '<strong>Local VideoJev-4B:</strong> per-frame probability curves.<br><strong>Cloud Gemini:</strong> downscaled JPEG batches → strict JSON.', 'gpu')}
    ${step('4', '<span class="blue">Fuse &amp; smooth</span>', 'Edge-weighted mean across overlapping windows + 3-cell smoothing; one continuous score curve per prompt.')}
    ${step('5', '<span class="blue">Hysteresis merge</span>', 'Threshold + min duration + gap merge (<code>min_event_score</code> 0.9 baseline / 0.5 improved); recall-first candidate intervals.')}
    ${step('6', '<span class="blue">Refine &amp; clip</span>', 'Second-pass boundary refinement → frame-snapped <code>Set Start / End</code> → clips cut at final intervals for human review.')}
  </div>
  <div class="formula"><strong>Scoring is deterministic and model-free:</strong> Event Recall@IoU0.3 / IoU0.5 · coverage · temporal mIoU · Complete Clip Rate (2 s tolerance, strict ±2 s both ends) · FP@0.3 / precision · candidate seconds &amp; review load · latency, RTF, peak VRAM, OOM.</div>
  <div class="score"><span>R@IoU.3</span><span>R@IoU.5</span><span>coverage</span><span>temporal mIoU</span><span>CCR (2 s)</span><span>FP@.3 / precision</span><span>review load</span><span>VRAM / OOM</span></div>
  <div class="foot"><span>Evidence-backed presets — baseline matched or beat improved on the 3 real Session-2 clips; prior Charades-STA ablations favour improved recall. Decision remains open.</span><span class="mono">0.5 s grid · hysteresis · frame-accurate</span></div>
</div></div>`;

const adaptersCard = `
<style>
  .compare{display:grid;grid-template-columns:1fr 1fr;gap:22px;margin-top:20px;flex:0 0 auto}
  .model{border:1px solid rgba(158,197,232,.24);border-radius:8px;padding:18px 22px 16px;background:linear-gradient(155deg,rgba(89,128,166,.19),rgba(20,24,28,.74))}
  .model.api{border-color:rgba(255,183,3,.36);background:linear-gradient(155deg,rgba(255,183,3,.09),rgba(20,24,28,.74))}
  .model h3{font-family:"Bahnschrift","Arial Narrow",sans-serif;font-size:29px;margin:9px 0 6px;letter-spacing:.01em}
  .model ul{margin:8px 0 0;padding-left:19px;font-size:15px;line-height:1.55;color:#c4d0d8}
  .model li{margin-bottom:5px}
  .kv{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:13px}
  .kv div{border-top:1px solid rgba(158,197,232,.22);padding-top:7px}
  .kv b{display:block;font-family:"Bahnschrift","Arial Narrow",sans-serif;font-size:22px;color:#eef4f8;font-weight:700}
  .kv small{font-size:11.5px;color:#93a0a9;letter-spacing:.04em;text-transform:uppercase}
  .iface{margin-top:17px;display:flex;align-items:center;gap:14px;flex-wrap:wrap;border:1px dashed rgba(158,197,232,.42);border-radius:6px;padding:11px 15px;background:rgba(20,24,28,.55);font-size:14.5px}
  .iface code{font-family:"Cascadia Mono","Consolas",monospace;font-size:14px;color:#dce9f3}
  .warn{margin-top:11px;color:#f2c879;font-size:13.5px}
</style>
<div class="card"><div class="grid"></div><span class="corner tl"></span><span class="corner tr"></span><span class="corner bl"></span><span class="corner br"></span>
<div class="content">
  <div class="eyebrow">Adapters · plug-and-play design</div>
  <h2>One interface. Two very different models.</h2>
  <div class="sub" style="font-size:17.5px">The pipeline never branches on vendor details: an adapter turns (video, prompt) into scored intervals. Swap a model without touching review or export code.</div>
  <div class="compare">
    <div class="model gpu">
      <span class="tag gpu">Local · on-prem GPU</span>
      <h3>VideoJev-4B</h3>
      <ul>
        <li>Probability curves per 30 s window; video <strong>never leaves the machine</strong>.</li>
        <li>Edge-weighted fusion &amp; hysteresis on the 0.5 s grid; frame-accurate boundaries.</li>
        <li>Measured on RTX 4060 Laptop 8 GB; no cloud quota or API dependency.</li>
      </ul>
      <div class="kv"><div><b>0</b><small>video upload to cloud</small></div><div><b>0</b><small>OOM downgrades</small></div><div><b>~250 s</b><small>first-process cold load</small></div></div>
    </div>
    <div class="model api">
      <span class="tag api">Cloud · Gemini API</span>
      <h3>Gemini 3.5-flash-lite</h3>
      <ul>
        <li>Downscaled JPEG frame batches → strict JSON interval parsing; no local GPU.</li>
        <li>Audited fallback <strong>gemini-3.1-flash-lite</strong>; 34 models listed, 4 callable audited.</li>
        <li>Fast wall-clock in the matched sample, quota-bound; no local VRAM readout.</li>
      </ul>
      <div class="kv"><div><b>5–17 s</b><small>per matched clip</small></div><div><b>3/3</b><small>detection completed</small></div><div><b>R@.3 1.00</b><small>Task-B live audit</small></div></div>
    </div>
  </div>
  <div class="iface"><span class="eyebrow" style="letter-spacing:.14em;color:#8eb2d4">VLMAdapter</span><code>name · version · requires_gpu · is_available() · propose(request) → ProposedInterval[]</code></div>
  <div class="warn"><strong>Honest boundary:</strong> <span style="color:#ffd166">mock</span> is explicit synthetic UI/workflow data — never a detection. Adding a future model needs a registered adapter + benchmark runner branch; the evaluation contract &amp; deterministic scorer are ready.</div>
  <div class="foot"><span>Admin → Benchmarks shows the adapter protocol, CLI entry point and KPI JSON schema.</span><span class="mono">benchmark_kpis.py · kpi_benchmark_v1</span></div>
</div></div>`;

const timingsCard = `
<style>
  .tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-top:24px}
  .tile{border:1px solid rgba(158,197,232,.26);border-top:3px solid #7fa4c9;border-radius:6px;padding:17px 17px 15px;background:linear-gradient(165deg,rgba(89,128,166,.2),rgba(20,24,28,.74));min-height:176px}
  .tile.amber{border-top-color:#ffb703}
  .tile .big{font-family:"Bahnschrift","Arial Narrow",sans-serif;font-size:47px;line-height:1;font-weight:700;color:#f5f8fa;margin:12px 0 6px;letter-spacing:-.3px}
  .tile .lbl{font-size:13px;letter-spacing:.11em;text-transform:uppercase;color:#9ec5e8;font-weight:700}
  .tile p{font-size:13.8px;line-height:1.45;color:#b8c5ce;margin:7px 0 0}
  .tile small{display:block;margin-top:6px;font-size:11.5px;color:#8e9aa3;line-height:1.4}
  .notes{margin-top:18px;display:grid;grid-template-columns:1.2fr .8fr;gap:18px}
  .note{border-left:3px solid #7fa4c9;padding:8px 14px;background:rgba(89,128,166,.11);font-size:14px;line-height:1.52;color:#c6d3dc}
  .note.amber{border-left-color:#ffb703;background:rgba(255,183,3,.08);color:#e7d5b3}
</style>
<div class="card"><div class="grid"></div><span class="corner tl"></span><span class="corner tr"></span><span class="corner bl"></span><span class="corner br"></span>
<div class="content">
  <div class="eyebrow">Real measured evidence · 8 GB RTX 4060 Laptop</div>
  <h2>What the real models actually took</h2>
  <div class="sub" style="font-size:17.5px">Warm worker unless noted; measured in Session 2 on the matched sample. The UI above uses the explicit <span class="accent">mock</span> adapter so the interaction is repeatable — these timings are measured separately on real models and never inferred from mock data.</div>
  <div class="tiles">
    <div class="tile amber"><div class="lbl">Gemini 3.5-flash-lite</div><div class="big">5–17 s</div><p>Live API total per matched clip (demo, cooking, driving); raw + refined prompts.</p><small>No local cold load or VRAM readout · API/quota-bound</small></div>
    <div class="tile"><div class="lbl">VideoJev-4B · 40 s demo</div><div class="big">386 s</div><p>Improved raw total incl. <strong>250 s</strong> first-process load; baseline 235 s with 135 s warm load.</p><small>Peak 7,556.8 MB · 0 OOM · 0 failed windows</small></div>
    <div class="tile"><div class="lbl">long_10min · real API+worker</div><div class="big">334.9 s</div><p>Job elapsed for a 600 s video, one prompt; <strong>56.9 s</strong> queue wait; 30 coarse + 7 refine windows.</p><small>Peak 7,556.76 MB · 0 OOM · 3 candidates at completion</small></div>
    <div class="tile"><div class="lbl">Cooperative cancel + retry</div><div class="big">10.8 s</div><p>Real cooking-clip job: Cancel → failed/canceled 1 → Retry HTTP 202 → done and candidate returned in <strong>10.8 s</strong>.</p><small>Reload-safe: fresh client polled the active long job to done</small></div>
  </div>
  <div class="notes">
    <div class="note"><strong>Cold-load caveat:</strong> first VideoJev process loaded in 250.0 s with cold OS page cache; later processes had warm page cache (135–234 s). Comparisons between modes are not like-for-like.</div>
    <div class="note amber"><strong>Not claimed:</strong> full 53-video held-out rerun, 20-minute and 30-minute long runs, or a 24 GB GPU benchmark were not executed. 2026-12-04 full-set numbers stay clearly labelled historical reference.</div>
  </div>
  <div class="foot"><span>Every KPI in this film is traceable to the committed Admin Benchmarks snapshot and Session-2 evidence files.</span><span class="mono">R@IoU.3/.5 · mIoU · CCR · FP · VRAM</span></div>
</div></div>`;

const zipCard = `
<style>
  .formats{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin-top:20px}
  .fmt{border:1px solid rgba(158,197,232,.25);border-radius:8px;padding:17px 18px 15px;background:linear-gradient(160deg,rgba(89,128,166,.18),rgba(20,24,28,.72));min-height:212px}
  .fmt.primary{border-color:rgba(255,183,3,.45)}
  .fmt h3{font-family:"Bahnschrift","Arial Narrow",sans-serif;font-size:25px;margin:9px 0 3px}
  .fmt .desc{font-size:13px;color:#9eabb4;min-height:34px;line-height:1.4}
  .fmt ul{margin:9px 0 0;padding-left:17px;font-size:13.5px;line-height:1.55;color:#c3cfd8}
  .checks{display:grid;grid-template-columns:repeat(2,1fr);gap:9px 22px;margin-top:17px}
  .chk{display:flex;gap:9px;align-items:flex-start;font-size:14px;line-height:1.42;color:#c8d4dd}
  .chk b{color:#8ee3b5;font-family:"Cascadia Mono","Consolas",monospace;font-size:13px;margin-top:1px}
  .real{margin-top:14px;border:1px dashed rgba(158,197,232,.36);border-radius:6px;padding:9px 14px;font-size:13px;color:#aebbc4;background:rgba(20,24,28,.52)}
</style>
<div class="card"><div class="grid"></div><span class="corner tl"></span><span class="corner tr"></span><span class="corner bl"></span><span class="corner br"></span>
<div class="content">
  <div class="eyebrow">Exports · privacy · real verification</div>
  <h2>Generated by the app. Verified on real evidence.</h2>
  <div class="sub" style="font-size:17px">One ZIP per dataset, built by the worker; clips cut at final saved intervals. The recorded Export screen above uses explicit mock detections; the archive facts below are from the real Session-2 exports.</div>
  <div class="formats">
    <div class="fmt primary"><span class="tag ok">Primary</span><h3>OpenLABEL 1.0.0</h3><div class="desc">Manifest, labels CSV, OpenLABEL JSON, README and clips at each final interval.</div><ul><li>Canonical label per item</li><li>No duplicated action names</li><li>Reviewer account PII excluded</li></ul></div>
    <div class="fmt"><span class="tag gpu">Variant</span><h3>ActivityNet-style JSON</h3><div class="desc">Adds <span class="mono">activitynet.json</span> with one localization record per candidate.</div><ul><li>Same canonical label + prompt fields</li><li>Final interval + score</li><li>OpenLABEL bundle retained</li></ul></div>
    <div class="fmt"><span class="tag gpu">Variant</span><h3>THUMOS-style CSV</h3><div class="desc">Adds <span class="mono">thumos.csv</span> — video, label, start, end, score.</div><ul><li>Flat table for evaluation scripts</li><li>Same canonical label + polarity</li><li>OpenLABEL bundle retained</li></ul></div>
  </div>
  <div class="checks">
    <div class="chk"><b>✓</b><span><strong>Rejected candidates stay in the archive</strong> with <span class="mono accent">label_polarity: "negative"</span> and their clip — reusable hard negatives.</span></div>
    <div class="chk"><b>✓</b><span><strong>No reviewer account identifiers</strong>, emails or <span class="mono">@</span> tokens; only <span class="mono">annotation_count</span> is carried.</span></div>
    <div class="chk"><b>✓</b><span><strong>One consolidated row per candidate</strong> by latest saved <span class="mono">reviewed_at</span>, tie-break annotation id; the free-text note is documented.</span></div>
    <div class="chk"><b>✓</b><span><strong>Real ZIPs verified:</strong> 6 items each; OpenLABEL 3,390,478 B · ActivityNet 3,391,810 B · THUMOS 3,391,086 B.</span></div>
  </div>
  <div class="real"><strong>Multi-reviewer adjudication is deferred:</strong> the Export screen shows a read-only note explaining that each candidate is exported once using its latest saved verdict; no conflict-resolution UI ships.</div>
  <div class="foot"><span>Admin → Export: select dataset + format (OpenLABEL default); rejected = negative; unreviewed included only when chosen.</span><span class="mono">manifest.json · labels.csv · openlabel.json · clips/</span></div>
</div></div>`;

const closingCard = `
<style>
  .stats{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-top:22px}
  .stat{border:1px solid rgba(158,197,232,.25);border-radius:6px;padding:15px 16px;background:rgba(89,128,166,.13)}
  .stat b{display:block;font-family:"Bahnschrift","Arial Narrow",sans-serif;font-size:37px;line-height:1;color:#f4f8fb}
  .stat span{display:block;margin-top:6px;font-size:12.5px;letter-spacing:.07em;text-transform:uppercase;color:#9ec5e8;font-weight:700}
  .lines{margin-top:20px;display:grid;gap:9px}
  .ln{display:flex;gap:12px;align-items:flex-start;font-size:16px;line-height:1.45;color:#d3dde4}
  .ln i{font-style:normal;color:#8ee3b5;font-weight:700;flex:none}
  .cmd{margin-top:17px;border:1px dashed rgba(158,197,232,.42);border-radius:6px;padding:10px 15px;background:rgba(20,24,28,.65);font-family:"Cascadia Mono","Consolas",monospace;font-size:13.5px;color:#dce9f3;line-height:1.55}
  .cmd span{color:#ffb703}
</style>
<div class="card"><div class="grid"></div><span class="corner tl"></span><span class="corner tr"></span><span class="corner bl"></span><span class="corner br"></span>
<div class="content">
  <div class="eyebrow">VLM Annotate · final MVP</div>
  <h1 style="font-size:66px;margin-top:10px">Delivered, measured, ready to present.</h1>
  <div class="sub" style="font-size:18px">One self-hostable workflow: VLM candidate proposal → frame-accurate human review → independent annotators → privacy-safe ML exports. Real evidence is separated from explicitly synthetic mock UI.</div>
  <div class="stats">
    <div class="stat"><b>501</b><span>backend tests passed</span></div>
    <div class="stat"><b>323</b><span>frontend tests passed</span></div>
    <div class="stat"><b>97</b><span>WSL engine tests</span></div>
    <div class="stat"><b>0</b><span>open critical defects</span></div>
  </div>
  <div class="lines">
    <div class="ln"><i>✓</i><span><strong>Admin Benchmarks tab + plug-and-play contract</strong> — real VideoJev/Gemini KPIs, 34-model audit, raw→refined A/B, long 10-min stress, historical label kept honest.</span></div>
    <div class="ln"><i>✓</i><span><strong>Reviewer + multi-user protection</strong> — synced timeline, frame stepping, Set Start/End, stale 412 preserved draft, independent Bruno context, mobile 390×844, 2-hour inactivity notice.</span></div>
    <div class="ln"><i>✓</i><span><strong>Adjudication is deferred, not claimed</strong> — independent rows are consolidated by latest <span class="mono">reviewed_at</span>; the read-only Export note states the policy plainly.</span></div>
  </div>
  <div class="cmd"><span>$</span> node frontend/qa/record_demo_video.cjs &amp;&amp; .venv/Scripts/python.exe scripts/build_demo_video.py<br><span>→</span> re-record &amp; rebuild all 3 videos + SRT from this repo — demo video is a backup, not a substitute for running it live.</div>
  <div class="foot"><span>Jan 8 check-in with Gordan → Jan 12 final presentation · every teammate should be able to run the live demo and explain the algorithm — split speaking parts.</span><span class="mono">main · released</span></div>
</div></div>`;

const mobileBg = `
<div class="card" style="padding:0">
  <div class="grid"></div><span class="corner tl"></span><span class="corner tr"></span><span class="corner bl"></span><span class="corner br"></span>
  <div style="position:absolute;left:62px;top:72px;width:340px;z-index:2">
    <div class="eyebrow">Review · mobile framing</div>
    <h2 style="font-size:46px;margin-top:10px">390×844<br>inside 1280×720</h2>
    <div class="rule" style="margin:20px 0"></div>
    <p style="font-size:17px;line-height:1.55;color:#b9c4cc;margin:0">The same Review screen recast for a phone viewport: fluid candidate list, touch controls <strong style="color:#edf1f4">≥44 px</strong>, no horizontal overflow, readable timeline and notes.</p>
    <div class="pillrow" style="margin-top:20px"><span class="pill">Mobile 390×844</span><span class="pill">Bruno's own verdict</span></div>
    <div class="foot" style="position:absolute;top:470px;width:340px;display:block;font-size:14px">Live capture, framed here in the film. Touch targets verified in preflight: 44 px frame/play controls, 87 px verdict buttons.</div>
  </div>
  <div style="position:absolute;left:474px;top:16px;width:332px;height:688px;border-radius:34px;border:2px solid rgba(158,197,232,.62);background:#0b0e10;z-index:1;box-shadow:0 18px 50px rgba(0,0,0,.55), inset 0 0 0 5px rgba(255,255,255,.025)"></div>
  <div style="position:absolute;left:478px;top:20px;width:324px;height:680px;border-radius:30px;border:1px solid rgba(158,197,232,.18);z-index:3;pointer-events:none"></div>
</div>`;

const accessCard = `
<style>
  .roles{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-top:20px}
  .role{border:1px solid rgba(158,197,232,.26);border-radius:8px;padding:16px 18px;background:linear-gradient(160deg,rgba(89,128,166,.19),rgba(20,24,28,.72))}
  .role b{display:block;font-family:"Bahnschrift","Arial Narrow",sans-serif;font-size:26px;color:#f2f6f9}
  .role span{display:block;font-size:13.5px;color:#b8c5ce;line-height:1.5;margin-top:5px}
  .role small{display:block;font-size:12px;color:#8eb2d4;letter-spacing:.1em;text-transform:uppercase;margin-top:10px;font-weight:700}
  .safeguards{display:grid;grid-template-columns:repeat(2,1fr);gap:12px 24px;margin-top:18px}
  .sg{display:flex;gap:10px;align-items:flex-start;font-size:15px;line-height:1.48;color:#cbd6de}
  .sg i{font-style:normal;color:#ffb703;font-weight:700;flex:none}
</style>
<div class="card"><div class="grid"></div><span class="corner tl"></span><span class="corner tr"></span><span class="corner bl"></span><span class="corner br"></span>
<div class="content">
  <div class="eyebrow">Access control · the first line of trust</div>
  <h2>Access without shortcuts</h2>
  <div class="sub" style="font-size:17.5px">Authentication is enforced on every protected API route and UI screen. Roles are global; dataset membership decides what each annotator can open.</div>
  <div class="roles">
    <div class="role"><b>Administrator</b><span>Users, invitations, password reset, exports, Benchmarks.</span><small>Global</small></div>
    <div class="role"><b>Dataset Administrator</b><span>Own datasets, membership, searches, exports; never user admin or Benchmarks.</span><small>Dataset scope</small></div>
    <div class="role"><b>Annotator</b><span>Only assigned datasets; reviews their own independent decisions.</span><small>Assigned scope</small></div>
  </div>
  <div class="safeguards">
    <div class="sg"><i>01</i><span><strong>Single-use invitations</strong> create Anna and Bruno; links are shown once for out-of-band sharing (no mail transport).</span></div>
    <div class="sg"><i>02</i><span><strong>Single-use password reset link</strong> expires in 30 minutes, is shown only once and revokes old sessions.</span></div>
    <div class="sg"><i>03</i><span><strong>2-hour sliding inactivity logout</strong> returns 401 with a readable notice on Sign in.</span></div>
    <div class="sg"><i>04</i><span><strong>Independent annotation rows</strong> per candidate and reviewer: one annotator never sees another's verdict or note.</span></div>
  </div>
  <div class="foot"><span>Live capture follows: admin sign-in, Users reset-link modal, invite dialog and dataset membership.</span><span class="mono">VLM_AUTH_REQUIRED=true</span></div>
</div></div>`;

const asyncCard = `
<style>
  .chain{display:grid;grid-template-columns:1fr 28px 1.25fr 28px 1.5fr 28px 1.15fr;gap:0;align-items:stretch;margin-top:20px}
  .node{border:1px solid rgba(158,197,232,.28);border-radius:8px;padding:15px 16px;background:linear-gradient(160deg,rgba(89,128,166,.19),rgba(20,24,28,.74));min-height:158px}
  .node b{display:block;font-family:"Bahnschrift","Arial Narrow",sans-serif;font-size:22px;color:#f2f6f9;margin-bottom:6px}
  .node p{font-size:13.5px;line-height:1.5;color:#bcc9d2;margin:0}
  .node code{font-family:"Cascadia Mono","Consolas",monospace;font-size:12px;color:#ffd166}
  .arrow{display:flex;align-items:center;justify-content:center;color:#7fa4c9;font-size:22px;font-weight:700}
  .facts{display:grid;grid-template-columns:1fr 1fr;gap:10px 24px;margin-top:19px}
  .fact{display:flex;gap:10px;font-size:14.5px;line-height:1.48;color:#c9d5dd}
  .fact i{font-style:normal;color:#ffb703;font-weight:700;flex:none}
  .fact strong{color:#eef3f6}
</style>
<div class="card"><div class="grid"></div><span class="corner tl"></span><span class="corner tr"></span><span class="corner bl"></span><span class="corner br"></span>
<div class="content">
  <div class="eyebrow">Async execution · job control · reload safety</div>
  <h2>Nothing blocks the browser</h2>
  <div class="sub" style="font-size:17.5px">Search and export are durable worker jobs. The browser owns no job state: it polls server state, so a refresh, a second tab or a reconnecting client sees the same truth.</div>
  <div class="chain">
    <div class="node"><b>API → 202</b><p><code>POST /datasets/:id/searches</code> validates scope and enqueues one job per video; returns immediately.</p></div>
    <div class="arrow">›</div>
    <div class="node"><b>Durable queue</b><p><code>ProcessingJob</code> rows with lease + heartbeat + attempt limit; a crashed worker's job is reclaimed, not lost.</p></div>
    <div class="arrow">›</div>
    <div class="node"><b>Staged worker</b><p><code>queued → preparing → scanning → refining → finalizing → clips</code><br>per-window counters and timings persisted in stages.</p></div>
    <div class="arrow">›</div>
    <div class="node"><b>Cooperative cancel</b><p>Cancel flags queued/running jobs; queue stops promptly. Retry creates fresh jobs; search shows Canceled + counts.</p></div>
  </div>
  <div class="facts">
    <div class="fact"><i>01</i><span><strong>Progressive results:</strong> completed videos' candidates become reviewable while the rest of the batch is still running.</span></div>
    <div class="fact"><i>02</i><span><strong>Real GPU probe:</strong> Cancel → failed/canceled 1 → Retry HTTP 202 → done with candidate in 10.8 s; a fresh client polled the 10-min job to completion.</span></div>
    <div class="fact"><i>03</i><span><strong>Reconnect-safe:</strong> progress, jobs and candidate lists are reconstructed from the API on reload; no browser-side queue or timers.</span></div>
    <div class="fact"><i>04</i><span><strong>Same path for real models:</strong> the UI above uses mock for a deterministic capture; real GPU workers consume the identical job contract.</span></div>
  </div>
  <div class="foot"><span>Plan then execute: the worker owns retries, stage metrics and stale-lease recovery; the browser only renders and requests actions.</span><span class="mono">GET /searches/:id · jobs · candidates</span></div>
</div></div>`;

const cards = [
  ['card_00_title.png', titleCard],
  ['card_01_access.png', accessCard],
  ['card_02_pipeline.png', pipelineCard],
  ['card_02_adapters.png', adaptersCard],
  ['card_03_async.png', asyncCard],
  ['card_03_timings.png', timingsCard],
  ['card_06_zip.png', zipCard],
  ['card_07_closing.png', closingCard],
  ['card_mobile_bg.png', mobileBg],
];

(async () => {
  fs.mkdirSync(outDir, { recursive: true });
  const browser = await launchBrowser();
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 1 });
    const page = await context.newPage();
    for (const [name, html] of cards) {
      await page.setContent(`<!doctype html><html><head><meta charset="utf-8"><style>${baseCss}</style></head><body>${html}</body></html>`, { waitUntil: 'load' });
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(120);
      const overflow = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, sh: document.documentElement.scrollHeight }));
      if (overflow.sw > 1280 || overflow.sh > 720) throw Error(`${name} overflows 1280x720: ${JSON.stringify(overflow)}`);
      await page.screenshot({ path: path.join(outDir, name), type: 'png' });
      console.log('CARD', name);
    }
    await context.close();
  } finally {
    await browser.close();
  }
  console.log('CARDS_OK', cards.length, '->', outDir);
})().catch((error) => { console.error('CARDS_FAIL', error); process.exitCode = 1; });
