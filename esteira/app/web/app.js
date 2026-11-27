/* Esteira de Genie Agents: frontend em React 18 + htm (sem etapa de build). */
"use strict";
const { useState, useEffect, useCallback, useContext, createContext } = React;
const html = htm.bind(React.createElement);

const ST = {
  EM_HOMOLOGACAO: ["run", "Em homologação"], REPROVADO: ["fail", "Reprovado na homologação"], AGUARDANDO_APROVACAO: ["warn", "Aguardando aprovação"],
  RECUSADO: ["fail", "Recusado pelo tech lead"], PUBLICANDO: ["run", "Publicando em produção"], CERTIFICADO: ["ok", "Certificado em produção"], ERRO: ["fail", "Erro na esteira"],
};
const pct = (x) => (x === null || x === undefined ? "–" : `${(100 * x).toLocaleString("pt-BR", { maximumFractionDigits: 1 })}%`);
const go = (h) => { location.hash = h; };
const Ctx = createContext({});

async function api(method, path, body) {
  const papel = localStorage.getItem("papel") || "curadora";
  const r = await fetch(path, { method, headers: { "Content-Type": "application/json", "X-Papel": papel }, body: body ? JSON.stringify(body) : undefined });
  const t = await r.text();
  let d; try { d = t ? JSON.parse(t) : null; } catch { d = { error: t }; }
  if (!r.ok) throw new Error((d && d.error) || `Erro ${r.status}`);
  return d;
}
function useData(loader, deps, everyMs) {
  const [s, set] = useState({ loading: true });
  const reload = useCallback(async () => { try { set({ data: await loader() }); } catch (e) { set({ error: e.message }); } }, deps); // eslint-disable-line
  useEffect(() => { reload(); if (!everyMs) return; const t = setInterval(reload, everyMs); return () => clearInterval(t); }, [reload]);
  return [s, reload];
}

const P = {
  bot: "M12 8V4M8 4h8M5 8h14v11H5zM9 13h.01M15 13h.01M9 17h6", check: "M5 12l5 5 9-10", shield: "M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z",
  rocket: "M5 15c-1.5 1.5-2 4-2 6 2 0 4.5-.5 6-2M9 15l-3-3c1-4 4-8 11-9-1 7-5 10-9 11zM14 7.01", mail: "M3 6h18v12H3zM3 6l9 7 9-7",
  arrow: "M5 12h14M13 6l6 6-6 6", spark: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z", ext: "M14 4h6v6M10 14L20 4M19 13v7H4V5h7",
  copy: "M9 9h11v11H9zM5 15H4V4h11v1", play: "M8 5l11 7-11 7z", chart: "M4 20V10M10 20V4M16 20v-7M22 20H2",
};
const Icon = ({ n, s = 18 }) => html`<svg width=${s} height=${s} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d=${P[n]} /></svg>`;
const Chip = ({ st, children }) => { const [c, l] = ST[st] || ["none", st || "Só em dev"]; return html`<span className=${"chip " + c}><i></i>${children || l}</span>`; };
const Loading = () => html`<div className="loading"><div className="spinner"></div></div>`;
const Head = ({ eyebrow, title, sub, crumbs, right }) => html`<div className="head"><div>${crumbs && html`<div className="crumbs">${crumbs}</div>`}${eyebrow && html`<div className="eyebrow">${eyebrow}</div>`}<h1>${title}</h1>${sub && html`<p>${sub}</p>`}</div>${right && html`<div className="row">${right}</div>`}</div>`;

function App() {
  const [hash, setHash] = useState(location.hash || "#/agentes");
  const [papel, setPapel] = useState(localStorage.getItem("papel") || "curadora");
  const [eu, setEu] = useState(null);
  const [pend, setPend] = useState(0);
  const [msg, setMsg] = useState(null);
  useEffect(() => { const f = () => { setHash(location.hash || "#/agentes"); window.scrollTo(0, 0); }; addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  useEffect(() => { api("GET", "/api/eu").then(setEu).catch(() => {}); }, []);
  useEffect(() => { const f = () => api("GET", "/api/promocoes?escopo=pendentes").then((r) => setPend(r.promocoes.length)).catch(() => {}); f(); const t = setInterval(f, 5000); return () => clearInterval(t); }, []);
  const toast = useCallback((text, err) => { setMsg({ text, err }); clearTimeout(toast.t); toast.t = setTimeout(() => setMsg(null), 4000); }, []);
  const trocar = (p) => { localStorage.setItem("papel", p); setPapel(p); go(p === "techlead" ? "#/aprovacoes" : "#/agentes"); };
  const parts = hash.replace(/^#\//, "").split("/");
  const views = { agentes: Agentes, promocoes: Promocao, aprovacoes: Aprovacoes, producao: Producao, notificacoes: Notificacoes };
  const View = views[parts[0]] || Agentes;
  const nav = [
    papel === "curadora" && ["agentes", "Meus Genie Agents", "bot"],
    papel === "techlead" && ["aprovacoes", "Aprovações", "shield"],
    ["producao", "Em produção", "rocket"], ["notificacoes", "E-mails da esteira", "mail"],
  ].filter(Boolean);
  const pessoa = (k, nome, sub) => html`<button className=${papel === k ? "on" : ""} onClick=${() => trocar(k)}><span className="avatar">${nome.split(" ").map((x) => x[0]).join("")}</span><span className="who"><b>${nome}</b><span>${sub}</span></span></button>`;
  return html`<${Ctx.Provider} value=${{ toast, papel, eu }}>
    <div className="shell">
      <aside className="side">
        <div className="brand"><div className="mark"><${Icon} n="rocket" s=${21} /></div><div><b>Esteira de Genie Agents</b><span>${eu ? eu.empresa : ""} · dev → homologação → produção</span></div></div>
        <nav className="nav">${nav.map(([id, l, ic]) => html`<a key=${id} href=${"#/" + id} className=${parts[0] === id ? "active" : ""}><${Icon} n=${ic} /> ${l}${id === "aprovacoes" && pend ? html`<span className="count">${pend}</span>` : null}</a>`)}</nav>
        ${eu && html`<div className="role"><small>Ver como (demonstração)</small><div className="opts">
          ${pessoa("curadora", eu.curadora.nome, "Curadora · cria os agentes")}${pessoa("techlead", eu.techlead.nome, "Tech lead · aprova produção")}</div></div>`}
      </aside>
      <main className="main"><${View} key=${hash + papel} args=${parts.slice(1)} /></main>
    </div>
    ${msg && html`<div className=${"toast" + (msg.err ? " err" : "")}>${msg.text}</div>`}
  <//>`;
}

// ---------------------------------------------------------------------------
function Agentes() {
  const { toast, eu } = useContext(Ctx);
  const [s, reload] = useData(() => api("GET", "/api/agentes"), [], 6000);
  const [busy, setBusy] = useState(null);
  if (s.loading) return html`<${Loading} />`;
  if (s.error) return html`<div className="card">${s.error}</div>`;
  async function promover(a) {
    setBusy(a.space_id);
    try { const p = await api("POST", `/api/agentes/${a.space_id}/promover`); toast("Pedido enviado: a esteira começou a homologação."); go(`#/promocoes/${p.id}`); }
    catch (e) { toast(e.message, true); setBusy(null); }
  }
  const ag = s.data.agentes;
  return html`<div className="stack">
    <${Head} eyebrow="Curadora" title="Meus Genie Agents" sub=${`Agentes que você criou no ambiente de desenvolvimento (pasta ${eu ? eu.pasta_dev : ""}). Quando um estiver pronto, envie para produção: a esteira publica em homologação, roda o gate e pede a aprovação do tech lead.`} />
    ${ag.length === 0 && html`<div className="card empty">Nenhum Genie Agent na sua pasta de desenvolvimento.</div>`}
    ${ag.map((a) => {
      const u = a.ultima, c = a.certificada;
      const ativo = u && ["EM_HOMOLOGACAO", "PUBLICANDO"].includes(u.status);
      return html`<div key=${a.space_id} className="card agent">
        <div>
          <div className="row"><${Icon} n="bot" /><h3>${a.titulo}</h3></div>
          <div className="soft small mt-s">${a.descricao}</div>
          <div className="envs">
            <div className="env"><small>Desenvolvimento</small><span className="chip ok"><i></i>Em edição</span></div><span className="arrow"><${Icon} n="arrow" /></span>
            <div className="env"><small>Homologação</small>${u ? html`<span className=${"chip " + ({ REPROVADO: "fail", ERRO: "fail", EM_HOMOLOGACAO: "run" }[u.status] || "ok")}><i></i>${u.status === "REPROVADO" ? `Reprovado · ${pct(u.acuracia)}` : u.status === "EM_HOMOLOGACAO" ? "Em homologação" : u.status === "ERRO" ? "Erro na esteira" : `Aprovado · ${pct(u.acuracia)}`}</span>` : html`<span className="chip none"><i></i>Nunca enviado</span>`}</div><span className="arrow"><${Icon} n="arrow" /></span>
            <div className="env"><small>Produção</small>${c ? html`<span className="chip ok"><i></i>Certificado</span>` : u && u.status === "AGUARDANDO_APROVACAO" ? html`<${Chip} st="AGUARDANDO_APROVACAO" />` : u && u.status === "PUBLICANDO" ? html`<${Chip} st="PUBLICANDO" />` : html`<span className="chip none"><i></i>Não publicado</span>`}</div>
          </div>
          ${u && html`<div className="small mt-s"><a href=${`#/promocoes/${u.id}`}>Ver a tentativa ${u.tentativa} (${u.criado_em})</a></div>`}
        </div>
        <div className="row" style=${{ flexDirection: "column", alignItems: "stretch" }}>
          <button className="btn primary" disabled=${ativo || busy === a.space_id} onClick=${() => promover(a)}><${Icon} n="rocket" s=${16} /> ${u && u.status === "REPROVADO" ? "Enviar de novo" : "Enviar para produção"}</button>
          <a className="btn" href=${a.url} target="_blank"><${Icon} n="ext" s=${15} /> Abrir no Genie (dev)</a>
        </div>
      </div>`;
    })}
  </div>`;
}

// ---------------------------------------------------------------------------
function Steps({ p, etapas }) {
  return html`<div className="steps">${etapas.map(([k, nome, sub], i) => {
    const e = p.etapas[k] || {};
    const icon = e.status === "ok" ? "✓" : e.status === "falha" ? "✕" : e.status === "aguardando" ? "…" : i + 1;
    return html`<div key=${k} className=${"step " + (e.status || "")}><div className="ball">${icon}</div><b>${nome}</b><span>${sub}</span></div>`;
  })}</div>`;
}

function Gate({ g, limiar }) {
  const b = g.benchmark || {};
  const ok = g.aprovado;
  const [abrir, setAbrir] = useState(null);
  return html`<div className="grid g2">
    <div className="card">
      <div className="row between"><h3>Benchmark em homologação</h3><span className=${"chip " + (b.acuracia >= limiar ? "ok" : "fail")}><i></i>${b.acuracia >= limiar ? "acima do mínimo" : "abaixo do mínimo"}</span></div>
      <div className="row mt" style=${{ alignItems: "flex-end", gap: "14px" }}><div className=${"big " + (b.acuracia >= limiar ? "ok" : "fail")}>${pct(b.acuracia)}</div><div className="soft">${b.num_correct} de ${b.num_questions} perguntas corretas<br />mínimo exigido: ${pct(limiar)}</div></div>
      <div className="bar mt"><div style=${{ width: `${100 * (b.acuracia || 0)}%`, background: b.acuracia >= limiar ? "var(--pass)" : "var(--fail)" }}></div><span className="lim" style=${{ left: `${100 * limiar}%` }}></span></div>
      <div className="small muted mt-s">Execução ${b.eval_run_id || ""} · ${b.duracao_s || "?"} s · API de benchmarks do Genie</div>
    </div>
    <div className="card"><h3>Requisitos do gate</h3>
      <div className="mt-s">${(g.requisitos || []).map((r) => html`<div key=${r.id} className="req"><span className="ic" style=${{ background: r.ok ? "var(--pass)" : "var(--fail)" }}>${r.ok ? "✓" : "✕"}</span><div><b>${r.nome}</b><div className="small muted">${r.detalhe}</div></div></div>`)}</div>
    </div>
    <div className="card" style=${{ gridColumn: "1 / -1", padding: 0, overflow: "hidden" }}>
      <div style=${{ padding: "16px 20px 10px" }}><h3>Perguntas do benchmark</h3><div className="small muted">Clique numa pergunta para comparar o SQL do Genie com o esperado.</div></div>
      <table><thead><tr><th>Pergunta</th><th>Resultado</th><th>Motivo</th></tr></thead><tbody>
        ${(b.perguntas || []).map((q, i) => html`<${React.Fragment} key=${i}>
          <tr className=${"click" + (q.avaliacao !== "GOOD" ? " bad" : "")} onClick=${() => setAbrir(abrir === i ? null : i)}><td>${q.pergunta}</td><td>${q.avaliacao === "GOOD" ? html`<span className="chip ok"><i></i>Correta</span>` : html`<span className="chip fail"><i></i>Errada</span>`}</td><td className="small">${(q.motivos || []).join(", ").replaceAll("_", " ").toLowerCase() || "–"}</td></tr>
          ${abrir === i && html`<tr><td colSpan="3"><div className="grid g2"><div><b className="small">SQL do Genie</b><pre className="sql">${q.sql_genie}</pre></div><div><b className="small">SQL esperado (benchmark)</b><pre className="sql">${q.sql_esperado}</pre></div></div></td></tr>`}
        <//>`)}
      </tbody></table>
    </div>
  </div>`;
}

function Sugestoes({ p, reload }) {
  const { toast } = useContext(Ctx);
  const [busy, setBusy] = useState(false);
  const s = p.sugestoes;
  async function gerar() { setBusy(true); try { await api("POST", `/api/promocoes/${p.id}/sugestoes`); await reload(); } catch (e) { toast(e.message, true); } setBusy(false); }
  const copiar = (t) => { navigator.clipboard && navigator.clipboard.writeText(t); toast("Copiado."); };
  return html`<div className="card genie">
    <div className="row between"><div className="row"><${Icon} n="spark" /><div><h3>GenieOps · Otimizar</h3><div className="small muted">Analisa as perguntas que falharam e a configuração do agente e propõe correções (etapa Otimizar do framework GenieOps).</div></div></div>
      <button className="btn dark" disabled=${busy} onClick=${gerar}><${Icon} n="spark" s=${15} /> ${busy ? "Analisando…" : s ? "Analisar de novo" : "Gerar sugestões"}</button></div>
    ${s && html`<div className="mt">
      <div className="note">${s.diagnostico}</div>
      <div className="mt">${(s.sugestoes || []).map((x, i) => html`<div key=${i} className="sug"><div className="row between"><div className="row"><span className="tag">${{ instrucao: "instrução", expressao_sql: "expressão SQL", exemplo_sql: "exemplo de SQL" }[x.tipo] || x.tipo}</span><b>${x.titulo}</b></div><button className="btn sm" onClick=${() => copiar(x.conteudo)}><${Icon} n="copy" s=${14} /> Copiar</button></div><pre className="sql">${x.conteudo}</pre>${x.perguntas_afetadas && x.perguntas_afetadas.length ? html`<div className="small muted mt-s">Corrige: ${x.perguntas_afetadas.join(" · ")}</div>` : null}</div>`)}</div>
      ${s.prompt_genie_code && html`<div className="sug mt" style=${{ borderColor: "#CFC6F5" }}><div className="row between"><b>Pedido pronto para o Genie Code</b><button className="btn sm" onClick=${() => copiar(s.prompt_genie_code)}><${Icon} n="copy" s=${14} /> Copiar</button></div><div className="mt-s">${s.prompt_genie_code}</div></div>`}
      <div className="row mt"><a className="btn primary" href=${p.dev.url} target="_blank"><${Icon} n="ext" s=${15} /> Abrir o agente de dev no Genie</a><span className="small muted">Modelo ${s.modelo} · ${s.gerado_em}</span></div>
    </div>`}
  </div>`;
}

function Decisao({ p, reload }) {
  const { toast, papel, eu } = useContext(Ctx);
  const [com, setCom] = useState("Benchmark e requisitos ok. Liberado para produção.");
  const [busy, setBusy] = useState(false);
  if (papel !== "techlead") return html`<div className="card row between"><div className="row"><${Icon} n="shield" /><div><h3>Aguardando o tech lead</h3><div className="small muted">${eu ? eu.techlead.nome : "O tech lead"} recebeu um e-mail para revisar e aprovar a ida para produção.</div></div></div><${Chip} st="AGUARDANDO_APROVACAO" /></div>`;
  async function decidir(decisao) { setBusy(true); try { await api("POST", `/api/promocoes/${p.id}/decidir`, { decisao, comentario: com }); toast(decisao === "aprovar" ? "Aprovado: publicando em produção." : "Recusado."); await reload(); } catch (e) { toast(e.message, true); } setBusy(false); }
  return html`<div className="card" style=${{ borderColor: "#E0A63A", borderWidth: "1.5px" }}>
    <div className="row"><${Icon} n="shield" /><h3>Aprovação para produção</h3></div>
    <div className="soft mt-s">Você é o tech lead. Revise o resultado do gate abaixo e decida.</div>
    <textarea className="input mt" rows="2" value=${com} onChange=${(e) => setCom(e.target.value)} aria-label="Comentário"></textarea>
    <div className="row mt"><button className="btn ok" disabled=${busy} onClick=${() => decidir("aprovar")}><${Icon} n="check" s=${16} /> Aprovar e publicar</button><button className="btn no" disabled=${busy} onClick=${() => decidir("recusar")}>Recusar</button></div>
  </div>`;
}

function Monitor({ p, reload }) {
  const { toast } = useContext(Ctx);
  const m = p.monitoramento, u = p.uso;
  const acao = async (path, txt) => { try { await api("POST", `/api/promocoes/${p.id}/${path}`); toast(txt); await reload(); } catch (e) { toast(e.message, true); } };
  const NOMES = { relevance_to_query: "Relevância da resposta", safety: "Segurança", qualidade_resposta: "Qualidade da resposta", qualidade_sql: "Qualidade do SQL", tem_sql: "Gerou SQL", tem_dados: "Trouxe dados", sem_erro: "Sem erro" };
  return html`<div className="card">
    <div className="row between"><div className="row"><${Icon} n="chart" /><div><h3>GenieOps em produção · Coletar e Avaliar</h3><div className="small muted">Conversas reais viram traces no MLflow e passam por juízes automáticos (relevância, segurança, qualidade da resposta e do SQL).</div></div></div>
      <div className="row"><button className="btn" disabled=${u && u.status === "rodando"} onClick=${() => acao("simular-uso", "Enviando perguntas de usuários ao agente de produção.")}><${Icon} n="play" s=${15} /> Simular uso</button>
        <button className="btn dark" disabled=${m && m.status === "rodando"} onClick=${() => acao("monitorar", "Job do GenieOps iniciado.")}><${Icon} n="chart" s=${15} /> Rodar GenieOps</button></div></div>
    ${u && html`<div className="small soft mt">Uso simulado: ${u.perguntas.length} de 6 perguntas respondidas${u.status === "rodando" ? "…" : "."}</div>`}
    ${m && m.status === "rodando" && html`<div className="note mt">GenieOps rodando (coletar → traces no MLflow → juízes)…${m.run_url ? html` <a href=${m.run_url} target="_blank">ver job</a>` : null}</div>`}
    ${m && m.juizes && html`<div className="mt"><div className="row small soft">${m.conversas} conversas coletadas · ${m.traces} traces novos · ${m.avaliadas} avaliadas ${m.run_url ? html`· <a href=${m.run_url} target="_blank">job</a>` : null}</div>
      <div className="mt-s">${Object.entries(m.juizes).map(([k, v]) => html`<div key=${k} className="judge"><span className="small">${NOMES[k] || k}</span><div className="bar"><div style=${{ width: `${100 * v}%`, background: v >= 0.8 ? "var(--pass)" : "#E0A63A" }}></div></div><b className="small">${pct(v)}</b></div>`)}</div></div>`}
  </div>`;
}

function Promocao({ args }) {
  const { eu } = useContext(Ctx);
  const id = args[0];
  const [s, reload] = useData(() => api("GET", `/api/promocoes/${id}`), [id], 3000);
  if (s.loading || !eu) return html`<${Loading} />`;
  if (s.error) return html`<div className="card">${s.error}</div>`;
  const p = s.data;
  const st = ST[p.status] || ["none", p.status];
  return html`<div className="stack">
    <${Head} crumbs=${html`<a href="#/agentes">Meus Genie Agents</a> / tentativa ${p.tentativa}`} eyebrow=${`Promoção · tentativa ${p.tentativa} · pedida por ${p.curadora_nome} em ${p.criado_em}`} title=${p.titulo} right=${html`<span className=${"chip " + st[0]} style=${{ fontSize: "13px", padding: "5px 12px" }}><i></i>${st[1]}</span>`} />
    <div className="card"><${Steps} p=${p} etapas=${eu.etapas} /></div>
    ${p.erro && html`<div className="note">${p.erro}</div>`}
    ${p.status === "CERTIFICADO" && html`<div className="card row" style=${{ gap: "22px" }}>
      <div className="seal">CERTIFICADO<br />PRODUÇÃO</div>
      <div style=${{ flex: 1 }}><h3>Publicado e certificado em produção</h3><div className="soft mt-s">${p.certificacao.mensagem}</div>
        <div className="row mt"><a className="btn primary" href=${p.prd.url} target="_blank"><${Icon} n="ext" s=${15} /> Abrir em produção</a><span className="small muted">Aprovado por ${p.aprovacao.nome} · ${p.aprovacao.em}</span></div></div></div>`}
    ${p.status === "AGUARDANDO_APROVACAO" && html`<${Decisao} p=${p} reload=${reload} />`}
    ${p.status === "REPROVADO" && html`<div className="banner"><${Icon} n="mail" /> Um e-mail foi enviado para ${p.curadora_nome} com o resultado. Corrija o agente de dev e envie de novo.</div>`}
    ${p.status === "REPROVADO" && html`<${Sugestoes} p=${p} reload=${reload} />`}
    ${p.gate && html`<${Gate} g=${p.gate} limiar=${eu.limiar} />`}
    ${p.status === "CERTIFICADO" && html`<${Monitor} p=${p} reload=${reload} />`}
    <div className="card"><h3>Execução da esteira</h3>
      ${eu.etapas.map(([k, nome]) => { const e = p.etapas[k] || {}; if (!e.log || !e.log.length) return null;
        return html`<details key=${k} className="mt-s" open=${e.status === "rodando"}><summary>${nome} · ${e.status}${e.inicio ? ` · ${e.inicio}` : ""}${e.info && e.info.run_url ? " · job" : ""}</summary>
          ${e.info && e.info.run_url && html`<a className="small" href=${e.info.run_url} target="_blank">Abrir a execução do job</a>`}<div className="log">${e.log.join("\n")}</div></details>`; })}
    </div>
  </div>`;
}

// ---------------------------------------------------------------------------
function Lista({ escopo, vazio }) {
  const [s] = useData(() => api("GET", `/api/promocoes?escopo=${escopo}`), [escopo], 5000);
  if (s.loading) return html`<${Loading} />`;
  const ps = s.data.promocoes;
  if (!ps.length) return html`<div className="card empty">${vazio}</div>`;
  return html`<div className="card" style=${{ padding: 0, overflow: "hidden" }}><table><thead><tr><th>Genie Agent</th><th>Curadora</th><th>Tentativa</th><th>Benchmark</th><th>Situação</th><th>Atualizado</th></tr></thead><tbody>
    ${ps.map((p) => html`<tr key=${p.id} className="click" onClick=${() => go(`#/promocoes/${p.id}`)}><td><b>${p.titulo}</b></td><td>${p.curadora_nome}</td><td>${p.tentativa}</td><td>${pct(p.acuracia)}</td><td><${Chip} st=${p.status} /></td><td className="small">${p.atualizado_em}</td></tr>`)}
  </tbody></table></div>`;
}
const Aprovacoes = () => html`<div className="stack"><${Head} eyebrow="Tech lead" title="Aprovações pendentes" sub="Agentes que passaram no gate de homologação e aguardam a sua aprovação para ir para produção." /><${Lista} escopo="pendentes" vazio="Nenhuma aprovação pendente." /><h3 className="mt">Já decididas</h3><${Lista} escopo="decididas" vazio="Nenhuma decisão ainda." /></div>`;

function Producao() {
  const [s] = useData(() => api("GET", "/api/promocoes?escopo=producao"), [], 6000);
  if (s.loading) return html`<${Loading} />`;
  const ps = s.data.promocoes;
  return html`<div className="stack"><${Head} eyebrow="Produção" title="Agentes certificados" sub="Genie Agents publicados em produção pela esteira, com o benchmark de certificação e quem aprovou." />
    ${!ps.length && html`<div className="card empty">Nenhum agente certificado ainda.</div>`}
    <div className="grid g2">${ps.map((p) => html`<div key=${p.id} className="card row click" style=${{ gap: "18px", cursor: "pointer" }} onClick=${() => go(`#/promocoes/${p.id}`)}>
      <div className="seal">CERTIFICADO</div><div><h3>${p.titulo}</h3><div className="soft small mt-s">${p.certificacao ? p.certificacao.mensagem : ""}</div><div className="small muted mt-s">${p.atualizado_em}</div></div></div>`)}</div></div>`;
}

function Notificacoes() {
  const [s] = useData(() => api("GET", "/api/notificacoes"), [], 5000);
  const [ver, setVer] = useState(null);
  if (s.loading) return html`<${Loading} />`;
  const ns = s.data.notificacoes;
  return html`<div className="stack"><${Head} eyebrow="Notificações" title="E-mails da esteira" sub="Cada mudança de etapa gera um e-mail: reprovação para a curadora, pedido de aprovação para o tech lead e certificação para os dois." />
    ${!ns.length && html`<div className="card empty">Nenhum e-mail ainda.</div>`}
    ${ns.length > 0 && html`<div className="card" style=${{ padding: 0, overflow: "hidden" }}><table><thead><tr><th>Assunto</th><th>Para</th><th>Criado</th><th>Enviado</th></tr></thead><tbody>
      ${ns.map((n) => html`<tr key=${n.id} className="click" onClick=${() => setVer(n)}><td><b>${n.assunto}</b></td><td className="small">${n.para.join(", ")}</td><td className="small">${n.criado_em}</td><td className="small">${n.enviado_em || "na fila"}</td></tr>`)}</tbody></table></div>`}
    ${ver && html`<div className="mail"><iframe srcDoc=${ver.html} title="E-mail"></iframe></div>`}
  </div>`;
}

ReactDOM.createRoot(document.getElementById("root")).render(html`<${App} />`);
