/* TruthLens AI: analyze page (React 18 + htm, no build step) */
(function () {
  const { useState, useEffect, useRef } = React;
  const html = htm.bind(React.createElement);
  const HISTORY_KEY = 'truthlens.history';
  const KIND = { image: 'Image', video: 'Video', audio: 'Audio', text: 'Text', code: 'Code' };
  const FALLBACK_MB = 50;
  // the same colour ramp the server uses for heatmaps (blue low, red high)
  const RAMP = [0, .25, .5, .75, 1].map(h => `rgb(${Math.round(h * 255)},${Math.round((1 - Math.abs(h - .5) * 2) * 180)},${Math.round((1 - h) * 120)})`);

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

  /* ---------- input ---------- */
  function FileInput({ info, onFile, busy }) {
    const [over, setOver] = useState(false);
    const ref = useRef();
    const accept = info ? Object.values(info.formats).flat().join(',') : undefined;
    const open = () => !busy && ref.current.click();
    return html`
      <div className=${'drop' + (over ? ' on' : '')} role="button" tabIndex="0"
        onClick=${open} onKeyDown=${e => (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), open())}
        onDragOver=${e => { e.preventDefault(); setOver(true); }} onDragLeave=${() => setOver(false)}
        onDrop=${e => { e.preventDefault(); setOver(false); onFile(e.dataTransfer.files[0]); }}>
        <strong>Drop a file here</strong>
        <p>Images, video, audio, documents or source code. You can also paste an image with Ctrl+V.</p>
        <span className="btn" aria-hidden="true">Choose file</span>
      </div>
      <input ref=${ref} type="file" hidden accept=${accept} onChange=${e => { onFile(e.target.files[0]); e.target.value = ''; }} />
      ${info && html`
        <dl className="formats">
          ${Object.entries(info.formats).map(([k, v]) => html`<${React.Fragment} key=${k}><dt>${KIND[k]}</dt><dd>${v.map(e => e.slice(1)).join(' ')}</dd><//>`)}
          <dt>Limit</dt><dd>${info.max_upload_mb} MB per file</dd>
        </dl>`}`;
  }

  function LinkInput({ onSubmit, busy }) {
    const [url, setUrl] = useState('');
    return html`
      <form onSubmit=${e => { e.preventDefault(); onSubmit(url.trim()); }}>
        <label className="field" htmlFor="url">Link to an image, video, audio file, document or web page</label>
        <div className="row">
          <input id="url" type="text" inputMode="url" autoComplete="off" spellCheck="false" value=${url}
            onChange=${e => setUrl(e.target.value)} placeholder="https://" />
          <button className="btn" disabled=${busy || !url.trim()}>Check link</button>
        </div>
        <p className="hint">Works with direct file links, YouTube, Instagram, TikTok, X, Facebook and Vimeo (clips up to 5 minutes).
          A news or blog page link checks the article text.</p>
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
          <span className="muted mono" style=${{ fontSize: '12px', display: 'flex', gap: '16px' }}><span>${n} words</span><span>${text.length.toLocaleString()} characters</span></span>
          <div className="row" style=${{ alignItems: 'center' }}>
            <label className="sr" htmlFor="mode">Content type</label>
            <select id="mode" value=${mode} onChange=${e => setMode(e.target.value)}>
              <option value="auto">Detect type automatically</option>
              <option value="text">Writing</option>
              <option value="code">Source code</option>
            </select>
            <button className="btn" disabled=${busy || !text.trim()} onClick=${send}>Analyze text</button>
          </div>
        </div>
        <p className="hint">Writing needs at least 40 words and code at least 5 lines. Press Ctrl+Enter to analyze.</p>
      </div>`;
  }

  /* ---------- result parts ---------- */
  function Meter({ value, level }) {
    return html`
      <div className="meter" role="img" aria-label=${value + ' percent'}>
        <i style=${{ width: value + '%', background: color(level) }}></i><b style=${{ left: '40%' }}></b><b style=${{ left: '60%' }}></b>
      </div>
      <div className="meter-scale"><span>Authentic</span><span>Unclear</span><span>AI or edited</span></div>`;
  }

  function Signals({ items }) {
    return html`
      <table className="plain sig"><tbody>
        ${items.map(s => html`
          <tr key=${s.name}>
            <td>${s.name}<span className="note">${s.note}</span></td>
            <td><div className="bar"><i style=${{ width: s.score + '%' }}></i></div></td>
            <td className="val">${Math.round(s.score)}</td>
          </tr>`)}
      </tbody></table>`;
  }

  function Timeline({ points }) {
    const max = Math.max(...points.map(p => p.s));
    const last = points[points.length - 1];
    return html`
      <div className="timeline" aria-label="Frame scores over time">
        ${points.map((p, i) => html`<div key=${i} className=${p.s === max ? 'peak' : ''} style=${{ height: Math.max(p.s, 2) + '%' }} title=${`${p.t} s: ${p.s}/100`}></div>`)}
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
        <div className="block" style=${{ marginTop: 0 }}>
          <h3>${r.kind === 'code' ? 'Annotated code' : 'Annotated text'}<small>${flagged} flagged</small></h3>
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
      <div className="block" style=${{ marginTop: 0 }}>
        <h3>${r.kind === 'audio' ? 'Spectrogram' : 'Heatmap'}</h3>
        <figure>
          <img src=${'data:image/png;base64,' + r.heatmap} alt=${caption} />
          <figcaption><span>${caption}</span>
            <span className="legend">Low ${RAMP.map(c => html`<span key=${c} style=${{ background: c }}></span>`)} High</span>
          </figcaption>
        </figure>
        ${r.timeline && r.timeline.length > 1 && html`
          <div className="block"><h3>Frame scores<small>${r.timeline.length} samples</small></h3><${Timeline} points=${r.timeline} /></div>`}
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
        <div className="result-head">
          <div>
            <p className="eyebrow" style=${{ marginBottom: '8px' }}>${KIND[r.kind]} result</p>
            <h2>${r.filename}</h2>
            <div className="file mono">Checked in ${r.elapsed < 1 ? 'under 1' : r.elapsed} s</div>
          </div>
          <div className="actions">
            <a className="btn" href=${'/api/report/' + r.id} download>Download PDF report</a>
            <button className="btn ghost" onClick=${copy}>${copied ? 'Link copied' : 'Copy result link'}</button>
            <button className="btn ghost" onClick=${onReset}>New check</button>
          </div>
        </div>
        <div className="result-grid">
          <div>
            <div className="score"><span className="num" style=${{ color: color(r.level) }}>${Math.round(r.fake)}<sup>%</sup></span></div>
            <div className="verdict" style=${{ color: color(r.level) }}>${r.verdict}</div>
            <p className="score-note">Estimated probability that this ${r.kind} is ${noun}.</p>
            <${Meter} value=${r.fake} level=${r.level} />
            ${r.signals && r.signals.length > 0 && html`<div className="block"><h3>Signal breakdown<small>0 to 100</small></h3><${Signals} items=${r.signals} /></div>`}
            <div className="block"><h3>Why this result</h3>
              <ol className="findings">${r.findings.map((f, i) => html`<li key=${i}>${f}</li>`)}</ol>
            </div>
          </div>
          <div>
            <${Evidence} r=${r} />
            <div className="block"><h3>File details</h3>
              <dl className="meta">${Object.entries(r.metadata).map(([k, v]) => html`<${React.Fragment} key=${k}><dt>${k}</dt><dd className=${k === 'SHA-256' ? 'mono' : ''}>${v}</dd><//>`)}</dl>
            </div>
          </div>
        </div>
        <p className="disclaimer">This is an automated estimate from forensic checks and detection models, not proof.
          Compression, screenshots and heavy editing can push real content toward a higher score. Confirm important media with the original source.</p>
      </section>`;
  }

  function History({ items, onOpen, onClear, busy }) {
    return html`
      <section className="section" style=${{ marginTop: '72px' }}>
        <div className="section-head">
          <div><h2>Recent checks</h2><p>Stored in this browser only. Results can be reopened for 1 hour while the server is running.</p></div>
          <div>
            ${items.length === 0 ? html`<p className="empty">Nothing checked yet.</p>` : html`
              <div className="scroll-x"><table className="plain history">
                <thead><tr><th>Time</th><th>Name</th><th>Type</th><th>Score</th><th>Verdict</th><th></th></tr></thead>
                <tbody>${items.map(h => html`
                  <tr key=${h.id}>
                    <td className="muted">${when(h.at)}</td>
                    <td style=${{ wordBreak: 'break-all' }}>${h.name}</td>
                    <td>${KIND[h.kind] || h.kind}</td>
                    <td className="num" style=${{ color: color(h.level) }}>${Math.round(h.fake)}%</td>
                    <td>${h.verdict}</td>
                    <td style=${{ textAlign: 'right' }}><button className="linkbtn" disabled=${busy} onClick=${() => onOpen(h.id)}>Open</button></td>
                  </tr>`)}
                </tbody>
              </table></div>
              <p style=${{ marginTop: '14px' }}><button className="linkbtn" onClick=${onClear}>Clear history</button></p>`}
          </div>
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
      window.scrollTo({ top: 0, behavior: 'smooth' });
    }

    const TABS = [['file', 'Upload file'], ['link', 'Paste link'], ['text', 'Text or code']];
    return html`
      <div className="wrap">
        <section className="intro">
          <p className="eyebrow">Deepfake and AI content detector</p>
          <h1>Find out if it was made by a machine.</h1>
          <p className="lede">Check photos, videos, voice recordings, documents and code. TruthLens runs forensic
            checks and detection models, then explains its score so you can judge the result yourself.</p>
        </section>

        <section className="section">
          <div className="section-head">
            <div>
              <h2>New check</h2>
              <p>Files are analysed on this server and deleted right after. Nothing is sent to third parties, except when you paste a link, which the server downloads.</p>
            </div>
            <div>
              <div className="tabs" role="tablist">
                ${TABS.map(([k, label]) => html`
                  <button key=${k} role="tab" aria-selected=${tab === k} onClick=${() => setTab(k)}>${label}</button>`)}
              </div>
              <div role="tabpanel">
                ${tab === 'file' && html`<${FileInput} info=${info} onFile=${upload} busy=${!!busy} />`}
                ${tab === 'link' && html`<${LinkInput} onSubmit=${checkLink} busy=${!!busy} />`}
                ${tab === 'text' && html`<${TextInput} onSubmit=${checkText} busy=${!!busy} max=${info ? info.max_text : 200000} />`}
              </div>
              ${busy && html`
                <div>
                  <div className="progress"><i></i></div>
                  <div className="status" style=${{ borderTop: 0, paddingTop: '12px' }}>
                    <span className="label">Analysing ${busy.label}</span>
                    <span className="mono muted">${elapsed} s</span>
                    <button className="linkbtn" onClick=${() => ctl.current && ctl.current.abort()}>Cancel</button>
                  </div>
                  ${elapsed > 8 && html`<p className="hint">Video and links take longer. Large files can need a minute.</p>`}
                </div>`}
              ${err && html`<div className="error" role="alert">${err}</div>`}
            </div>
          </div>
        </section>

        ${res && html`<${Result} r=${res} onReset=${reset} innerRef=${resRef} />`}

        <${History} items=${hist} onOpen=${openResult} busy=${!!busy}
          onClear=${() => { setHist([]); saveHistory([]); }} />
      </div>`;
  }

  ReactDOM.createRoot(document.getElementById('app')).render(html`<${App} />`);
})();
