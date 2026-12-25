"use strict";
const $ = id => document.getElementById(id);
let token = "", selected = null, offset = 0, total = 0, query = "", generation = 0;
const pageSize = 15;
function status(message) { $("status").textContent = message; }
async function request(path, options = {}) {
    const headers = {Authorization: "Bearer " + token, ...options.headers};
    if (options.body && !(options.body instanceof FormData)) headers["Content-Type"] = "application/json";
    const response = await fetch(path, {...options, headers, cache: "no-store"});
    if (response.status === 401) throw new Error("Invalid or expired candidate token.");
    if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(typeof error.detail === "string" ? error.detail : "Request failed.");
    }
    return response.status === 204 ? null : response.json();
}
function run(action) {
    return async event => {
        event?.preventDefault();
        const current = generation;
        const button = event?.currentTarget;
        if (button && button.tagName === "BUTTON") button.disabled = true;
        try { await action(current); }
        catch (error) { if (current === generation) status(error.message || "Request failed."); }
        finally {
            if (button && button.tagName === "BUTTON") {
                button.disabled = button.id === "prev" ? offset === 0 :
                    button.id === "next" ? offset + pageSize >= total : false;
            }
        }
    };
}
function signOut() {
    generation++;
    token = ""; selected = null; offset = 0; total = 0; query = "";
    for (const id of ["token", "facts", "description", "search", "cv"]) $(id).value = "";
    for (const id of ["jobs", "result", "job-count"]) $(id).replaceChildren();
    $("consent").checked = false;
    $("open-job").hidden = true; $("open-job").removeAttribute("href");
    $("selected").textContent = "Select a current listing first.";
    $("workspace").hidden = true; $("login").hidden = false; $("logout").hidden = true;
    status("");
}
function selectJob(job) {
    selected = job;
    $("selected").textContent = job.t + " · " + job.c + " · " + job.l;
    $("open-job").href = job.u;
    $("open-job").hidden = false;
    $("description").value = "";
    $("consent").checked = false;
    $("result").replaceChildren();
    for (const item of $("jobs").children) item.setAttribute("aria-pressed", String(item.dataset.id === job.id));
}
async function loadJobs(current) {
    const params = new URLSearchParams({q: query, limit: pageSize, offset});
    const result = await request("/v1/jobs?" + params);
    if (current !== generation) return;
    total = result.total;
    $("job-count").textContent = total ? `${offset + 1}–${Math.min(offset + pageSize, total)} of ${total} current listings` : "No current listings. Import a fresh jobs.json snapshot.";
    $("jobs").replaceChildren();
    for (const job of result.jobs) {
        const button = document.createElement("button");
        button.className = "job"; button.dataset.id = job.id;
        button.setAttribute("aria-pressed", String(selected?.id === job.id));
        const title = document.createElement("strong"), meta = document.createElement("small");
        title.textContent = job.t; meta.textContent = [job.c, job.l, job.s].join(" · ");
        button.append(title, meta); button.onclick = () => selectJob(job);
        $("jobs").append(button);
    }
    $("prev").disabled = offset === 0;
    $("next").disabled = offset + pageSize >= total;
}
$("login-form").addEventListener("submit", run(async current => {
    token = $("token").value.trim();
    const profile = await request("/v1/me/profile");
    if (current !== generation) return;
    $("facts").value = profile.facts.map(f => f.text).join("\n");
    $("login").hidden = true; $("workspace").hidden = false; $("logout").hidden = false; $("token").value = "";
    status("Signed in."); await loadJobs(current);
}));
$("logout").onclick = signOut;
$("search-form").addEventListener("submit", run(async current => { query = $("search").value; offset = 0; await loadJobs(current); }));
$("prev").onclick = run(async current => { if (offset >= pageSize) offset -= pageSize; await loadJobs(current); });
$("next").onclick = run(async current => { if (offset + pageSize < total) offset += pageSize; await loadJobs(current); });
$("extract").onclick = run(async current => {
    const file = $("cv").files[0];
    if (!file || file.size > 2 * 1024 * 1024) throw new Error("Choose a CV file under 2 MB.");
    const body = new FormData(); body.append("file", file);
    const result = await request("/v1/cv/extract", {method:"POST", body});
    if (current !== generation) return;
    $("facts").value = result.text;
    $("cv").value = "";
    status((result.truncated ? "Extracted text was truncated. " : "") + "Review, redact and format your facts before saving.");
});
$("save").onclick = run(async current => {
    const facts = $("facts").value.split("\n").map(x => x.trim()).filter(Boolean);
    if (!facts.length || facts.length > 30 || facts.some(x => x.length < 3 || x.length > 400)) throw new Error("Use 1–30 facts, each 3–400 characters.");
    const saved = await request("/v1/me/profile", {method:"PUT", body:JSON.stringify({facts})});
    if (current === generation) {
        $("facts").value = saved.facts.map(f => f.text).join("\n");
        $("result").replaceChildren();
        status("Reviewed facts saved. Evidence IDs follow the saved fact order (F01, F02, …).");
    }
});
$("erase").onclick = run(async current => {
    if (!confirm("Delete your saved facts?")) return;
    await request("/v1/me/profile", {method:"DELETE"});
    if (current === generation) { $("facts").value = ""; $("result").replaceChildren(); status("Saved facts deleted."); }
});
$("delete-account").onclick = run(async current => {
    if (!confirm("Permanently delete your account and revoke the token?")) return;
    await request("/v1/me", {method:"DELETE"});
    if (current === generation) { signOut(); status("Account deleted."); }
});
function addText(parent, tag, text) {
    const node = document.createElement(tag); node.textContent = text; parent.append(node); return node;
}
function renderDraft(data) {
    const root = $("result"), draft = data.draft;
    root.replaceChildren();
    const grounded = item => item.text + " [" + item.fact_ids.join(", ") + "]";
    function list(title, items, formatter = x => x) {
        addText(root, "h3", title);
        if (!items.length) { addText(root, "p", "None returned."); return; }
        const ul = document.createElement("ul"); root.append(ul);
        for (const item of items) addText(ul, "li", formatter(item));
    }
    addText(root, "h3", "Draft · review required");
    if (draft.matches) {
        addText(root, "p", draft.summary);
        list("Evidence from your facts", draft.matches, x => x.requirement + " [" + x.fact_ids.join(", ") + "]");
        list("Questions to ask", draft.questions_to_ask);
    } else {
        addText(root, "p", grounded(draft.headline));
        addText(root, "p", grounded(draft.summary));
        list("CV bullets", draft.bullets, grounded);
        list("Cover letter", draft.cover_letter_paragraphs, grounded);
    }
    list("Unverified requirements", draft.unverified_requirements);
    addText(root,"p", "Your remaining AI attempts today: " + data.remaining_today);
}
let aiBusy = false;
function draft(mode) {
    return run(async current => {
        if (aiBusy) return;
        if (!selected) throw new Error("Select a job first.");
        if (!$("consent").checked) throw new Error("Please explicitly consent to this AI request.");
        if ($("description").value.trim().length < 40) throw new Error("Paste at least 40 characters of the listing description.");
        const jobId = selected.id;
        aiBusy = true; $("consent").checked = false;
        $("result").replaceChildren(); status("Preparing draft…");
        try {
            const response = await request("/v1/ai/" + mode, {method:"POST", body:JSON.stringify({
                job_id:jobId, job_description:$("description").value, consent_to_openai:true
            })});
            if (current === generation && selected?.id === jobId) { renderDraft(response); status("Draft ready. Verify every claim."); }
        } finally { aiBusy = false; }
    });
}
$("match").onclick = draft("match"); $("tailor").onclick = draft("tailor");
