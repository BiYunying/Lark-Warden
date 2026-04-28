const runId = document.body.dataset.runId;
const runTitle = document.getElementById("run-title");
const runSummary = document.getElementById("run-summary");
const metaStatus = document.getElementById("meta-status");
const metaStep = document.getElementById("meta-step");
const metaArtifacts = document.getElementById("meta-artifacts");
const timelineEl = document.getElementById("timeline");
const artifactsEl = document.getElementById("artifacts");
const approvalsEl = document.getElementById("approvals");
const stepsEl = document.getElementById("steps");

async function fetchRun() {
  const response = await fetch(`/api/runs/${runId}`);
  if (!response.ok) {
    throw new Error("Failed to fetch run");
  }
  return response.json();
}

function renderTimeline(events) {
  timelineEl.innerHTML = "";
  events.forEach((event) => {
    const item = document.createElement("div");
    item.className = "timeline-item";
    item.innerHTML = `
      <strong>#${event.sequence} ${event.event_type}</strong>
      <div class="status">${new Date(event.created_at).toLocaleString()}</div>
      <pre>${JSON.stringify(event.payload_json, null, 2)}</pre>
    `;
    timelineEl.appendChild(item);
  });
}

function renderArtifacts(artifacts) {
  artifactsEl.innerHTML = "";
  artifacts.forEach((artifact) => {
    const item = document.createElement("div");
    item.className = "artifact-item";
    const url = artifact.url ? `<a href="${artifact.url}" target="_blank">${artifact.url}</a>` : "<span>无外链</span>";
    item.innerHTML = `
      <strong>${artifact.artifact_key}</strong>
      <div class="status">${artifact.artifact_type}</div>
      <div>${url}</div>
    `;
    artifactsEl.appendChild(item);
  });
}

function renderApprovals(approvals) {
  approvalsEl.innerHTML = "";
  approvals.forEach((approval) => {
    const item = document.createElement("div");
    item.className = "approval-item";
    const controls =
      approval.status === "pending"
        ? `<button data-action="approve" data-approval-key="${approval.approval_key}">批准并继续</button>`
        : "";
    item.innerHTML = `
      <strong>${approval.stage}</strong>
      <div class="status">${approval.status}</div>
      <p>${approval.prompt}</p>
      ${controls}
    `;
    approvalsEl.appendChild(item);
  });
}

function renderSteps(steps) {
  stepsEl.innerHTML = "";
  steps.forEach((step) => {
    const item = document.createElement("div");
    item.className = "step-item";
    item.innerHTML = `
      <strong>${step.step_key}</strong>
      <div class="status">${step.status} · retries ${step.retries}</div>
      <pre>${JSON.stringify(step.output_json || step.input_json, null, 2)}</pre>
    `;
    stepsEl.appendChild(item);
  });
}

function renderRun(payload) {
  const { run, artifacts, approvals, steps, events } = payload;
  runTitle.textContent = run.title || "Agent-Pilot Run";
  runSummary.textContent = run.trigger_text || "暂无触发文本";
  metaStatus.textContent = `状态：${run.status}`;
  metaStep.textContent = `当前步骤：${run.current_step}`;
  metaArtifacts.textContent = `产物数：${artifacts.length}`;
  renderTimeline(events);
  renderArtifacts(artifacts);
  renderApprovals(approvals);
  renderSteps(steps);
}

async function postAction(action, extra = {}) {
  await fetch(`/api/runs/${runId}/actions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action, ...extra }),
  });
}

document.addEventListener("click", async (event) => {
  const target = event.target;
  if (!(target instanceof HTMLElement)) return;
  if (target.matches("[data-action='approve']")) {
    await postAction("approve", { approval_key: target.dataset.approvalKey });
  }
  if (target.matches("[data-action='continue']")) {
    await postAction("continue_run");
  }
  if (target.matches("[data-action='retry']")) {
    await postAction("retry_step");
  }
  if (target.matches("[data-action='regen-risks']")) {
    await postAction("regenerate_doc_section", { section_slug: "risks" });
  }
  if (target.matches("[data-action='regen-slide-3']")) {
    await postAction("regenerate_slide", { page_number: 3 });
  }
});

async function bootstrap() {
  const payload = await fetchRun();
  renderRun(payload);

  const source = new EventSource(`/api/runs/${runId}/stream`);
  source.addEventListener("update", async () => {
    const latest = await fetchRun();
    renderRun(latest);
  });
}

bootstrap().catch((error) => {
  runSummary.textContent = String(error);
});
