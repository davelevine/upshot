// The Weekly Upshot's body (editions.py writes each edition), shared by the page (loaded before app.js) and audio.mjs:
// Listen's audio is timed by the blocks this draws, so the page and the audio must draw the same ones. Under the
// headline and its date line, which the page draws as for a story: the lead image, the upshot, then each section's
// paragraphs under their leads. What only the eye needs (sources, labels, the image's credit) is marked .unsaid, sits
// inside its block, and isn't read aloud. Sets globalThis.Edition.
//
// h: { esc, text(s) -> HTML for a sentence (the page links CVEs), cite(url) -> HTML for a source, flag(urls) -> a
// label or '', image: whether to draw the lead image }. Section names are SECTIONS'.
(() => {
  const SECTIONS = { security: 'Security', ai: 'AI', infrastructure: 'Infrastructure', engineering: 'Software engineering', regulation: 'Regulation' };
  const sources = (p, h) => p.cites.map(u => h.cite(u)).filter(Boolean).join('<span class="sep">, </span>');
  function body(ed, h) {
    const image = h.image && ed.image
      ? `<figure class="hero"><img src="${h.esc(ed.image.src)}" alt=""><figcaption class="unsaid">Image: ${h.cite(ed.image.story, true)}</figcaption></figure>` : '';
    const upshot = `<div class="todo tldr"><b>The upshot</b><ul>${ed.upshot.map(p =>
      `<li>${h.text(p.text)} <span class="cites unsaid">${sources(p, h)}</span></li>`).join('')}</ul></div>`;
    const sections = ed.sections.map(s => `<h2 class="ed-sec" data-cat="${h.esc(s.key)}">${h.esc(SECTIONS[s.key] || s.key)}</h2>${s.paragraphs.map(p =>
      `${p.lead ? `<h3 class="lead">${h.esc(p.lead)}</h3>` : ''}<p class="lp">${h.text(p.text)}<span class="pfoot unsaid">${h.flag(p.cites)}<span class="cites">${sources(p, h)}</span></span></p>`).join('')}`).join('');
    return image + upshot + sections;
  }
  // What Listen says for the headline's block: the edition's name and week, then its headline.
  const spokenTitle = (ed, range) => `The Weekly Upshot, ${range}. ${ed.headline}`;
  globalThis.Edition = { SECTIONS, body, spokenTitle };
})();
