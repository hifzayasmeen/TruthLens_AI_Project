/* TruthLens AI: analyze page (React 18 + htm, no build step) */
(function () {
  const { useState, useEffect, useRef } = React;
  const html = htm.bind(React.createElement);
  const HISTORY_KEY = 'truthlens.history';
  const KIND = { image: 'Image', video: 'Video', audio: 'Audio', text: 'Text', code: 'Code' };
  const FALLBACK_MB = 50;
  // the same colour ramp the server uses for heatmaps (blue low, red high)
  const RAMP = [0, .25, .5, .75, 1].map(h => `rgb(${Math.round(h * 255)},${Math.round((1 - Math.abs(h - .5) * 2) * 180)},${Math.round((1 - h) * 120)})`);
  const TYPES = [
    { kind: 'image', title: 'Images', text: 'AI generated photos, face swaps and edited pictures.', tab: 'file' },
    { kind: 'video', title: 'Video', text: 'Deepfake faces, lip sync mismatch and frame tampering.', tab: 'file' },
    { kind: 'audio', title: 'Audio', text: 'Cloned voices and text to speech recordings.', tab: 'file' },
    { kind: 'text', title: 'Writing', text: 'Essays, articles, PDF and Word documents, web pages.', tab: 'text' },
    { kind: 'code', title: 'Code', text: 'Source code from AI assistants in 25+ languages.', tab: 'text' },
  ];

  const I = (name, cls) => html`<svg className=${'i' + (cls ? ' ' + cls : '')} aria-hidden="true"><use href=${'/assets/icons.svg#' + name} /></svg>`;
  const loadHistory = () => { try { return JSON.parse(localStorage.getItem(HISTORY_KEY)) || []; } catch (e) { return []; } };
  const saveHistory = h => { try { localStorage.setItem(HISTORY_KEY, JSON.stringify(h)); } catch (e) {} };
  const mb = n => (n / 1048576).toFixed(1) + ' MB';
  const words = t => (t.match(/\S+/g) || []).length;
  const when = ms => new Date(ms).toLocaleString([], { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
  const color = level => `var(--${level || 'mixed'})`;

  async function post(path, body, signal) {
    const r = await fetch(path, { method: 'POST', body, signal });
    const raw = await r.text();
    let d = {};
    try { d = JSON.parse(raw); } catch (e) {}
    if (!r.ok || d.fake === undefined) {
      const detail = Array.isArray(d.detail) ? d.detail.map(x => x.msg).join('. ') : d.detail;
      throw new Error(detail || `The server did not return a result (status ${r.status}). Check the terminal running the server.`);
    }
    return d;
  }

  /* ---------- inputs ---------- */
  function FileInput({ info, onFile, busy }) {
    const [over, setOver] = useState(false);
    const ref = useRef();
    const accept = info ? Object.values(info.formats).flat().join(',') : undefined;
    const open = () => !busy && ref.current.click();
    return html`
      <div className=${'drop' + (over ? ' on' : '')} role="button" tabIndex="0" aria-label="Choose a file to analyse"
        onClick=${open} onKeyDown=${e => (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), open())}
        onDragOver=${e => { e.preventDefault(); setOver(true); }} onDragLeave=${() => setOver(false)}
        onDrop=${e => { e.preventDefault(); setOver(false); onFile(e.dataTransfer.files[0]); }}>
        <div className="tile">${I('upload', 'lg')}</div>
        <strong>Drop a file here or browse</strong>
        <p>Up to ${info ? info.max_upload_mb : FALLBACK_MB} MB. You can also paste an image with Ctrl+V.</p>
        <span className="btn" aria-hidden="true">${I('upload', 'sm')} Choose file</span>
        <div className="types">
          ${TYPES.map(t => html`<span key=${t.kind}>${I(t.kind, 'sm')} ${t.title}</span>`)}
        </div>
      </div>
      <input ref=${ref} type="file" hidden accept=${accept} onChange=${e => { onFile(e.target.files[0]); e.target.value = ''; }} />`;
  }

  function LinkInput({ onSubmit, busy }) {
    const [url, setUrl] = useState('');
    return html`
      <form onSubmit=${e => { e.preventDefault(); onSubmit(url.trim()); }}>
        <label className="field" htmlFor="url">Link to check</label>
        <div className="search">
          ${I('search')}
          <input id="url" type="text" inputMode="url" autoComplete="off" spellCheck="false" value=${url}
            onChange=${e => setUrl(e.target.value)} placeholder="Paste a link to a video, image, audio file or article" />
          ${url && html`<button type="button" className="clear" aria-label="Clear link" onClick=${() => setUrl('')}>${I('close', 'sm')}</button>`}
          <button className="btn" disabled=${busy || !url.trim()}><span>Check link</span>${I('arrow', 'sm')}</button>
        </div>
        <div className="sources">
          <span>Works with</span>
          ${['YouTube', 'Instagram', 'TikTok', 'X', 'Facebook', 'Vimeo', 'Direct file links', 'News articles'].map(s => html`<span key=${s} className="chip">${s}</span>`)}
        </div>
        <p className="hint">Video links are limited to clips of 5 minutes. An article link checks the written text of the page.</p>
      </form>`;
  }

  function TextInput({ onSubmit, busy, max }) {
    const [text, setText] = useState('');
    const [mode, setMode] = useState('auto');
    const n = words(text);
    const send = () => text.trim() && onSubmit(text, mode);
    return html`
      <div>
        <label className="field" htmlFor="txt">Paste writing or source code</label>
        <textarea id="txt" value=${text} maxLength=${max} spellCheck="false"
          onChange=${e => setText(e.target.value)} onKeyDown=${e => e.key === 'Enter' && (e.ctrlKey || e.metaKey) && send()}
          placeholder="Paste an essay, article, message, assignment or a piece of code"></textarea>
        <div className="textbar">
          <span className="muted mono inline" style=${{ fontSize: '12px', gap: '16px' }}><span>${n} words</span><span>${text.length.toLocaleString()} characters</span></span>
          <div className="inline">
            <label className="sr" htmlFor="mode">Content type</label>
            <select id="mode" value=${mode} onChange=${e => setMode(e.target.value)}>
              <option value="auto">Detect type automatically</option>
              <option value="text">Writing</option>
              <option value="code">Source code</option>
            </select>
            <button className="btn" disabled=${busy || !text.trim()} onClick=${send}>Analyze text ${I('arrow', 'sm')}</button>
          </div>
        </div>
        <p className="hint">Writing needs at least 40 words and code at least 5 lines. Press Ctrl+Enter to analyze.</p>
      </div>`;
  }

  /* ---------- result parts ---------- */
  function Ring({ value, level }) {
    const c = 2 * Math.PI * 60;
    return html`
      <div className="ring" role="img" aria-label=${Math.round(value) + ' percent'}>
        <svg viewBox="0 0 148 148"><circle className="track" cx="74" cy="74" r="60" />
          <circle className="val" cx="74" cy="74" r="60" stroke=${color(level)} strokeDasharray=${`${c * value / 100} ${c}`} /></svg>
        <div><b style=${{ color: color(level) }}>${Math.round(value)}%</b><span>fake probability</span></div>
      </div>`;
  }

  function Scale({ value, level }) {
    return html`
      <div className="scale">
        <div className="real"></div><div className="mixed"></div><div className="fake"></div>
      </div>
      <div className="scale-wrap"><span className="scale-pin" style=${{ left: value + '%', top: '-11px', background: color(level) }}></span></div>
      <div className="scale-labels"><span>Authentic 0 to 39</span><span>Unclear</span><span>AI or edited 60 to 100</span></div>`;
  }

  function Signals({ items }) {
    return html`<div>${items.map(s => html`
      <div className="sig-row" key=${s.name}>
        <div><b>${s.name}</b><small>${s.note}</small></div>
        <div className="bar"><i style=${{ width: s.score + '%', background: 'var(--accent)' }}></i></div>
        <span className="v">${Math.round(s.score)}</span>
      </div>`)}</div>`;
  }

  function Timeline({ points }) {
    const max = Math.max(...points.map(p => p.s));
    const last = points[points.length - 1];
    return html`
      <div className="timeline" aria-label="Frame scores over time">
        ${points.map((p, i) => html`<div key=${i} className=${p.s === max ? 'peak' : ''} style=${{ height: Math.max(p.s, 3) + '%' }} title=${`${p.t} s: ${p.s}/100`}></div>`)}
      </div>
      <div className="timeline-axis"><span>0 s</span><span>${last.t} s</span></div>`;
  }

  function TextView({ items }) {
    const paras = [];
    items.forEach(h => { if (h.p || !paras.length) paras.push([]); paras[paras.length - 1].push(h); });
    return html`
      <div className="textview">
        ${paras.map((p, i) => html`<p key=${i}>${p.map((h, j) => html`<${React.Fragment} key=${j}>${h.f ? html`<mark title=${h.why}>${h.t}</mark>` : h.t}${' '}<//>`)}</p>`)}
      </div>`;
  }

  function CodeView({ items }) {
    return html`
      <div className="textview codeview">
        ${items.map((h, i) => html`<div key=${i} className=${h.f === 1 ? 'ai' : h.f === 2 ? 'hu' : ''} title=${h.why}>${h.t || ' '}</div>`)}
      </div>`;
  }

  function Evidence({ r }) {
    if (r.highlights) {
      const flagged = r.highlights.filter(h => h.f === 1).length;
      const human = r.highlights.filter(h => h.f === 2).length;
      return html`
        <div className="card">
          <div className="card-head"><h3>${I('eye')} ${r.kind === 'code' ? 'Annotated code' : 'Annotated text'}</h3><small>${flagged} flagged</small></div>
          ${r.kind === 'code' ? html`<${CodeView} items=${r.highlights} />` : html`<${TextView} items=${r.highlights} />`}
          <div className="key">
            <span className="k-ai">${r.kind === 'code' ? 'AI style comment or boilerplate' : 'Phrase that AI models overuse'}</span>
            ${r.kind === 'code' && human > 0 && html`<span className="k-hu">Human work trace</span>`}
          </div>
        </div>`;
    }
    if (!r.heatmap) return null;
    const caption = r.kind === 'audio' ? 'Mel spectrogram of the first 30 seconds. Warm colours are louder frequencies.'
      : r.kind === 'video' ? `Most suspicious frame (${r.metadata['Most suspicious frame'] || ''}). Red areas show the strongest inconsistency.`
      : 'Error level heatmap. Red areas show the strongest compression inconsistency.';
    return html`
      <div className="card">
        <div className="card-head"><h3>${I('target')} ${r.kind === 'audio' ? 'Spectrogram' : 'Heatmap'}</h3></div>
        <figure>
          <img src=${'data:image/png;base64,' + r.heatmap} alt=${caption} />
          <figcaption><span>${caption}</span>
            <span className="legend">Low ${RAMP.map(c => html`<span key=${c} style=${{ background: c }}></span>`)} High</span>
          </figcaption>
        </figure>
        ${r.timeline && r.timeline.length > 1 && html`
          <div style=${{ marginTop: '28px' }}>
            <div className="card-head"><h3>${I('video')} Frame scores</h3><small>${r.timeline.length} samples</small></div>
            <${Timeline} points=${r.timeline} />
          </div>`}
      </div>`;
  }

  function Result({ r, onReset, innerRef }) {
    const [copied, setCopied] = useState(false);
    const copy = () => {
      const link = location.origin + '/?r=' + r.id;
      (navigator.clipboard ? navigator.clipboard.writeText(link) : Promise.reject()).then(
        () => { setCopied(true); setTimeout(() => setCopied(false), 1800); },
        () => window.prompt('Copy this link', link));
    };
    const noun = r.kind === 'text' || r.kind === 'code' ? 'written by AI' : 'AI generated or manipulated';
    return html`
      <section className="result" ref=${innerRef} aria-live="polite">
        <div className="card pad-lg">
          <div className="summary">
            <${Ring} value=${r.fake} level=${r.level} />
            <div>
              <span className=${'badge ' + r.level}>${r.verdict}</span>
              <h2>${r.filename}</h2>
              <p>Estimated probability that this ${r.kind} is ${noun}.</p>
              <div className="meta-chips">
                <span>${I(r.kind, 'sm')} ${KIND[r.kind]}</span>
                <span>${I('clock', 'sm')} ${r.elapsed < 1 ? 'Under 1' : r.elapsed} s</span>
                ${r.metadata.Size && html`<span>${I('tag', 'sm')} ${r.metadata.Size}</span>`}
              </div>
            </div>
            <div className="actions">
              <a className="btn" href=${'/api/report/' + r.id} download>${I('download', 'sm')} Download PDF report</a>
              <button className="btn ghost" onClick=${copy}>${I('copy', 'sm')} ${copied ? 'Link copied' : 'Copy result link'}</button>
              <button className="btn ghost" onClick=${onReset}>${I('refresh', 'sm')} New check</button>
            </div>
          </div>
          <${Scale} value=${r.fake} level=${r.level} />
        </div>
        <div className="result-grid">
          <div className="stack">
            ${r.signals && r.signals.length > 0 && html`
              <div className="card"><div className="card-head"><h3>${I('gauge')} Signal breakdown</h3><small>0 to 100</small></div><${Signals} items=${r.signals} /></div>`}
            <div className="card"><div className="card-head"><h3>${I('book')} Why this result</h3></div>
              <ol className="findings">${r.findings.map((f, i) => html`<li key=${i}>${f}</li>`)}</ol>
            </div>
          </div>
          <div className="stack">
            <${Evidence} r=${r} />
            <div className="card"><div className="card-head"><h3>${I('tag')} File details</h3></div>
              <dl className="meta">${Object.entries(r.metadata).map(([k, v]) => html`<${React.Fragment} key=${k}><dt>${k}</dt><dd className=${k === 'SHA-256' ? 'mono' : ''}>${v}</dd><//>`)}</dl>
            </div>
          </div>
        </div>
        <p className="note">${I('alert', 'sm')}<span>This is an automated estimate from forensic checks and detection models, not proof.
          Compression, screenshots and heavy editing can push real content toward a higher score. Confirm important media with the original source.</span></p>
      </section>`;
  }

  function History({ items, onOpen, onClear, busy }) {
    return html`
      <section className="section">
        <div className="section-title">
          <div><h2>Recent checks</h2><p>Saved in this browser only. Results can be reopened for 1 hour while the server is running.</p></div>
          ${items.length > 0 && html`<button className="btn ghost small" onClick=${onClear}>Clear history</button>`}
        </div>
        <div className="card">
          ${items.length === 0 ? html`
            <div className="empty"><div className="tile">${I('history')}</div><b style=${{ color: 'var(--ink)' }}>No checks yet</b><span>Your results will be listed here.</span></div>` : html`
            <div className="scroll-x"><table className="plain history">
              <thead><tr><th>Name</th><th>Score</th><th>Verdict</th><th>Time</th><th></th></tr></thead>
              <tbody>${items.map(h => html`
                <tr key=${h.id}>
                  <td><div className="name"><span className="tile">${I(h.kind)}</span>${h.name}</div></td>
                  <td className="mono" style=${{ color: color(h.level), fontWeight: 600 }}>${Math.round(h.fake)}%</td>
                  <td><span className=${'badge ' + (h.level || 'mixed')}>${h.verdict}</span></td>
                  <td className="muted" style=${{ whiteSpace: 'nowrap' }}>${when(h.at)}</td>
                  <td style=${{ textAlign: 'right' }}><button className="btn ghost small" disabled=${busy} onClick=${() => onOpen(h.id)}>Open</button></td>
                </tr>`)}
              </tbody>
            </table></div>`}
        </div>
      </section>`;
  }

  /* ---------- page ---------- */
  function App() {
    const [tab, setTab] = useState('file');
    const [info, setInfo] = useState(null);
    const [busy, setBusy] = useState(null);
    const [elapsed, setElapsed] = useState(0);
    const [err, setErr] = useState('');
    const [res, setRes] = useState(null);
    const [hist, setHist] = useState(loadHistory);
    const ctl = useRef(null);
    const resRef = useRef(null);
    const checkRef = useRef(null);
    const busyRef = useRef(false);

    useEffect(() => { fetch('/api/status').then(r => r.json()).then(setInfo).catch(() => {}); }, []);
    useEffect(() => { const id = new URLSearchParams(location.search).get('r'); if (id) openResult(id); }, []);
    useEffect(() => {
      if (!busy) return;
      const t = setInterval(() => setElapsed(Math.floor((Date.now() - busy.start) / 1000)), 500);
      return () => clearInterval(t);
    }, [busy]);
    useEffect(() => {
      const onPaste = e => {
        if (e.target.closest && e.target.closest('textarea, input')) return;
        const f = e.clipboardData && e.clipboardData.files[0];
        if (f) { e.preventDefault(); setTab('file'); upload(f); }
      };
      window.addEventListener('paste', onPaste);
      return () => window.removeEventListener('paste', onPaste);
    });

    function show(d) {
      setRes(d);
      history.replaceState(null, '', '?r=' + d.id);
      setTimeout(() => resRef.current && resRef.current.scrollIntoView({ behavior: 'smooth', block: 'start' }), 60);
    }

    function remember(d) {
      setHist(prev => {
        const next = [{ id: d.id, name: d.filename, kind: d.kind, fake: d.fake, verdict: d.verdict, level: d.level, at: Date.now() },
          ...prev.filter(h => h.id !== d.id)].slice(0, 15);
        saveHistory(next);
        return next;
      });
    }

    async function send(path, body, label) {
      if (busyRef.current) return;
      busyRef.current = true;
      ctl.current = new AbortController();
      setErr(''); setElapsed(0); setBusy({ label, start: Date.now() });
      try { const d = await post(path, body, ctl.current.signal); show(d); remember(d); }
      catch (e) { setErr(e.name === 'AbortError' ? 'Check cancelled.' : e.message); }
      finally { busyRef.current = false; setBusy(null); }
    }

    function upload(f) {
      if (!f) return;
      const limit = (info ? info.max_upload_mb : FALLBACK_MB) * 1048576;
      if (f.size > limit) { setErr(`This file is ${mb(f.size)}. The limit is ${limit / 1048576} MB.`); return; }
      const fd = new FormData(); fd.append('file', f, f.name || 'pasted-image.png');
      send('/api/analyze', fd, f.name || 'pasted image');
    }

    function checkLink(url) {
      if (!url) return;
      const fd = new FormData(); fd.append('url', url);
      send('/api/analyze-url', fd, url);
    }

    function checkText(text, mode) {
      const fd = new FormData(); fd.append('text', text); fd.append('mode', mode);
      send('/api/analyze-text', fd, 'pasted ' + (mode === 'code' ? 'code' : 'text'));
    }

    async function openResult(id) {
      setErr('');
      try {
        const r = await fetch('/api/result/' + encodeURIComponent(id));
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || 'Result not found.');
        show(d);
      } catch (e) { setErr(e.message); history.replaceState(null, '', location.pathname); }
    }

    function reset() {
      setRes(null); setErr('');
      history.replaceState(null, '', location.pathname);
      checkRef.current && checkRef.current.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }

    function pick(t) {
      setTab(t.tab);
      checkRef.current && checkRef.current.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }

    const TABS = [['file', 'Upload file', 'upload'], ['link', 'Paste link', 'link'], ['text', 'Text or code', 'code']];
    const stage = elapsed < 2 ? 'Uploading' : elapsed < 6 ? 'Running forensic checks on' : 'Building the score and heatmap for';
    return html`
      <section className="hero">
        <div className="wrap">
          <div>
            <p className="eyebrow">${I('shield', 'sm')} Deepfake and AI content detector</p>
            <h1>Find out if it was made by a machine.</h1>
            <p className="lede">Check photos, videos, voice recordings, documents and code. TruthLens runs forensic
              checks and detection models, then explains its score so you can judge the result yourself.</p>
            <div className="stats">
              <div><b>5</b><span>content types</span></div>
              <div><b>28</b><span>checks and models</span></div>
              <div><b>70+</b><span>file formats</span></div>
            </div>
          </div>
          <img className="hero-art" src="/assets/img/hero.svg" width="560" height="440"
            alt="A portrait being scanned with a heatmap over the face, next to an audio waveform and a code snippet, with a 92 percent fake verdict" />
        </div>
      </section>

      <div className="wrap">
        <div className="card pad-lg checker" id="check" ref=${checkRef}>
          <div className="checker-top">
            <div className="seg" role="tablist" aria-label="Input type">
              ${TABS.map(([k, label, icon]) => html`
                <button key=${k} role="tab" aria-selected=${tab === k} onClick=${() => setTab(k)}>${I(icon, 'sm')} ${label}</button>`)}
            </div>
            <span className="privacy">${I('lock', 'sm')} Files are analysed on this server and deleted right after</span>
          </div>
          <div role="tabpanel">
            ${tab === 'file' && html`<${FileInput} info=${info} onFile=${upload} busy=${!!busy} />`}
            ${tab === 'link' && html`<${LinkInput} onSubmit=${checkLink} busy=${!!busy} />`}
            ${tab === 'text' && html`<${TextInput} onSubmit=${checkText} busy=${!!busy} max=${info ? info.max_text : 200000} />`}
          </div>
          ${busy && html`
            <div className="busy" role="status">
              <span className="spinner"></span>
              <span className="label">${stage} ${busy.label}</span>
              <span className="mono muted">${elapsed} s</span>
              <button className="linkbtn" onClick=${() => ctl.current && ctl.current.abort()}>Cancel</button>
            </div>
            ${elapsed > 8 && html`<p className="hint">Video and links take longer. Large files can need a minute.</p>`}`}
          ${err && html`<div className="error" role="alert">${I('alert')}<span>${err}</span></div>`}
        </div>

        ${res && html`<${Result} r=${res} onReset=${reset} innerRef=${resRef} />`}

        <section className="section">
          <div className="section-title">
            <div><h2>What you can check</h2><p>Pick a type to jump to the right input.</p></div>
            <a className="more" href="/how-it-works">See every check ${I('arrow', 'sm')}</a>
          </div>
          <div className="grid g5">
            ${TYPES.map(t => html`
              <button key=${t.kind} className="card feature" onClick=${() => pick(t)}>
                <div className="tile">${I(t.kind)}</div>
                <h3>${t.title}</h3>
                <p>${t.text}</p>
                ${info && html`<div className="chips">${info.formats[t.kind].slice(0, 4).map(e => html`<span key=${e} className="chip">${e.slice(1)}</span>`)}</div>`}
              </button>`)}
          </div>
        </section>

        <section className="section">
          <div className="section-title">
            <div><h2>Three steps to a verdict</h2><p>No account needed. Results come with an explanation, not just a number.</p></div>
            <a className="more" href="/how-it-works">Read the method ${I('arrow', 'sm')}</a>
          </div>
          <div className="grid g3">
            ${[['upload', 'Add your content', 'Upload a file, paste a link from social media or paste text and code.'],
               ['cpu', 'Automatic analysis', 'Forensic checks and trained models look for traces of generation and editing.'],
               ['download', 'Review and share', 'See the score, heatmap and reasons, then download a PDF report.']].map(([icon, title, text], i) => html`
              <div key=${icon} className="card step">
                <span className="num">0${i + 1}</span>
                <div className="tile">${I(icon)}</div>
                <h3>${title}</h3>
                <p className="muted" style=${{ margin: '6px 0 0', fontSize: '14px' }}>${text}</p>
              </div>`)}
          </div>
        </section>

        <${History} items=${hist} onOpen=${openResult} busy=${!!busy}
          onClear=${() => { setHist([]); saveHistory([]); }} />
      </div>`;
  }

  ReactDOM.createRoot(document.getElementById('app')).render(html`<${App} />`);
})();
