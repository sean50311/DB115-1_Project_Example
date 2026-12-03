// I'm in — frontend. Plain JS: every action is a fetch() to the REST API.
// The login token is kept in sessionStorage, which is per browser tab, so
// two tabs can be logged in as two different users at the same time.

const $ = (sel) => document.querySelector(sel);
const PERIODS = Array.from({ length: 14 }, (_, i) => i + 8); // 8..21

// ------------------------------------------------------------- helpers
function getSession() {
  try { return JSON.parse(sessionStorage.getItem("session")); } catch { return null; }
}
function setSession(s) {
  try { s ? sessionStorage.setItem("session", JSON.stringify(s)) : sessionStorage.removeItem("session"); } catch {}
}

async function api(method, path, body) {
  const s = getSession();
  const opts = { method, headers: {} };
  if (s) opts.headers.Authorization = "Bearer " + s.token;
  if (body instanceof FormData) opts.body = body;
  else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch("/api" + path, opts);
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && s) { setSession(null); showAuth(); }
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "show" + (isError ? " error" : "");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.className = ""), 3500);
}

// Wrap an async handler: show errors from the backend as a red toast.
const safe = (fn) => async (...args) => {
  try { await fn(...args); } catch (e) { toast(e.message, true); }
};

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
const STATUS_LABEL = { Ongoing: "進行中", Finished: "已結束", Joined: "已加入",
                       Left: "已退出", Active: "使用中", Removed: "已移除" };
const badge = (v) => `<span class="badge ${esc(v)}">${esc(STATUS_LABEL[v] ?? v)}</span>`;
const roleName = (r) => ({ Admin: "管理員", User: "一般使用者" }[r] ?? r);
const periods = (r) => r.start_period == null ? "" :
  (r.start_period === r.end_period ? `${r.start_period}` : `${r.start_period}–${r.end_period}`);
const room = (r) => r.room_name ? `${r.building_name} ${r.room_name}` : "";

// columns: [label, (row) => html]
function table(el, rows, columns, empty = "查無資料。") {
  if (!rows.length) { el.innerHTML = `<div class="empty">${empty}</div>`; return; }
  const head = columns.map(([label]) => `<th>${esc(label)}</th>`).join("");
  const body = rows.map((r) => "<tr>" + columns.map(([, f]) => `<td>${f(r)}</td>`).join("") + "</tr>").join("");
  el.innerHTML = `<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

const formData = (form) => Object.fromEntries(new FormData(form).entries());
const today = () => new Date().toLocaleDateString("sv"); // YYYY-MM-DD, local time

// --------------------------------------------------------- auth screens
function showAuth() {
  $("#auth-view").hidden = false;
  $("#app-view").hidden = true;
  $("#whoami").hidden = true;
  document.body.classList.remove("is-admin");
}

function showApp() {
  const s = getSession();
  $("#auth-view").hidden = true;
  $("#app-view").hidden = false;
  $("#whoami").hidden = false;
  $("#who-name").textContent = `${s.user.user_name} (#${s.user.user_id})`;
  $("#who-role").textContent = s.user.is_admin ? "管理員" : "一般使用者";
  document.body.classList.toggle("is-admin", !!s.user.is_admin);
  switchTab("events");
}

$("#login-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  const d = formData(e.target);
  const res = await api("POST", "/login", { user_id: d.user_id.trim(), password: d.password });
  setSession(res);
  e.target.reset();
  showApp();
}));

$("#signup-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  const d = formData(e.target);
  const { user_id } = await api("POST", "/signup", d);
  const res = await api("POST", "/login", { user_id, password: d.password });
  setSession(res);
  e.target.reset();
  showApp();
  toast(`帳號建立成功！你的 User ID 是 ${user_id}，之後請用它登入。`);
}));

$("#logout-btn").addEventListener("click", async () => {
  await api("POST", "/logout").catch(() => {});
  setSession(null);
  showAuth();
});

// ----------------------------------------------------------------- tabs
const tabLoaders = {};
function switchTab(name) {
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((s) => (s.hidden = s.id !== "tab-" + name));
  if (tabLoaders[name]) safe(tabLoaders[name])();
}
$("#tabs").addEventListener("click", (e) => {
  if (e.target.dataset.tab) switchTab(e.target.dataset.tab);
});

let buildingsCache = null;
async function fillBuildings(select, withAll) {
  buildingsCache ??= await api("GET", "/buildings");
  select.innerHTML = (withAll ? `<option value="">全部建築物</option>` : "") +
    buildingsCache.map((b) => `<option>${esc(b.building_name)}</option>`).join("");
}

// ------------------------------------------------ available study events
let eventsState = { page: 1, course: "" };

async function loadEvents() {
  const q = new URLSearchParams({ page: eventsState.page, course: eventsState.course });
  const res = await api("GET", "/events?" + q);
  table($("#events-table"), res.items, [
    ["日期", (r) => esc(r.event_date)],
    ["節次", (r) => esc(periods(r))],
    ["課程", (r) => esc(r.course_name)],
    ["授課教師", (r) => esc(r.instructor_name)],
    ["教室", (r) => esc(room(r))],
    ["人數", (r) => `${r.joined} / ${r.user_max}`],
    ["", (r) => `<button class="small" data-event="${r.event_id}">詳細資訊</button>`],
  ], "目前沒有可加入的讀書會。");
  $("#events-page").textContent = `第 ${res.page} 頁`;
  $("#events-prev").disabled = res.page <= 1;
  $("#events-next").disabled = !res.has_more;
}
tabLoaders.events = loadEvents;

$("#events-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  eventsState = { page: 1, course: formData(e.target).course.trim() };
  await loadEvents();
}));
$("#events-prev").addEventListener("click", safe(async () => { eventsState.page--; await loadEvents(); }));
$("#events-next").addEventListener("click", safe(async () => { eventsState.page++; await loadEvents(); }));

// Any "Details" button anywhere opens the event dialog.
document.addEventListener("click", (e) => {
  const id = e.target.dataset?.event;
  if (id) safe(openEvent)(id);
});

let dialogEventId = null;
async function openEvent(id) {
  const ev = await api("GET", `/events/${id}`);
  dialogEventId = id;
  $("#event-detail").innerHTML = `
    <h2>${esc(ev.course_name)} ${badge(ev.status)}</h2>
    <dl>
      <dt>讀書會編號</dt><dd>${ev.event_id}</dd>
      <dt>說明</dt><dd>${esc(ev.content || "—")}</dd>
      <dt>授課教師</dt><dd>${esc(ev.instructor_name)}</dd>
      <dt>發起人</dt><dd>${esc(ev.owner_name)} (#${ev.owner_id})</dd>
      <dt>時間</dt><dd>${esc(ev.event_date)}，第 ${esc(periods(ev))} 節</dd>
      <dt>教室</dt><dd>${esc(room(ev))}</dd>
      <dt>人數</dt><dd>${ev.joined} / ${ev.user_max}</dd>
    </dl>`;
  const ongoing = ev.status === "Ongoing";
  $("#dialog-join").hidden = !ongoing || ev.i_joined;
  $("#dialog-leave").hidden = !ongoing || !ev.i_joined;
  $("#event-dialog").showModal();
}

$("#dialog-close").addEventListener("click", () => $("#event-dialog").close());
$("#dialog-join").addEventListener("click", safe(async () => {
  await api("POST", `/events/${dialogEventId}/join`);
  toast("加入成功！");
  await openEvent(dialogEventId);
}));
$("#dialog-leave").addEventListener("click", safe(async () => {
  await api("POST", `/events/${dialogEventId}/leave`);
  toast("已退出讀書會。");
  await openEvent(dialogEventId);
}));
$("#event-dialog").addEventListener("close", () => {
  const active = document.querySelector("#tabs button.active")?.dataset.tab;
  if (active && tabLoaders[active]) safe(tabLoaders[active])();
});

// -------------------------------------------------------- create event
const createForm = $("#create-form");
createForm.start_period.innerHTML = PERIODS.map((p) => `<option>${p}</option>`).join("");

tabLoaders.create = async () => {
  if (!createForm.event_date.value) createForm.event_date.value = today();
  createForm.event_date.min = today();
  if (!$("#create-building").options.length) {
    await fillBuildings($("#create-building"), false);
    await loadCreateRooms();
  }
  await refreshGrid();
};

$("#create-course-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  const rows = await api("GET", "/courses?" + new URLSearchParams({ name: formData(e.target).name }));
  createForm.course_id.innerHTML = rows.map((c) =>
    `<option value="${c.course_id}">${esc(c.course_name)} — ${esc(c.instructor_name)} (${esc(c.lecture_time)})</option>`).join("");
  toast(rows.length ? `找到 ${rows.length} 門課程，請在下方選擇。` : "查無課程。", !rows.length);
}));

async function loadCreateRooms() {
  const rooms = await api("GET", "/classrooms?" + new URLSearchParams({ building: $("#create-building").value }));
  createForm.classroom_id.innerHTML = rooms.map((r) =>
    `<option value="${r.classroom_id}">${esc(r.room_name)} （可容納 ${r.capacity_size} 人）</option>`).join("");
}

// Show which periods of the chosen room/date are already booked.
async function refreshGrid() {
  const id = createForm.classroom_id.value, d = createForm.event_date.value;
  if (!id || !d) { $("#period-grid").innerHTML = ""; return; }
  const booked = new Set((await api("GET", `/classrooms/${id}/booked?date=${d}`)).map((b) => b.event_period));
  const start = +createForm.start_period.value, dur = +createForm.duration.value;
  $("#period-grid").innerHTML = PERIODS.map((p) => {
    const cls = [booked.has(p) && "booked", p >= start && p < start + dur && "picked"].filter(Boolean).join(" ");
    return `<span class="${cls}" title="${booked.has(p) ? "已借用" : "可借用"}">${p}</span>`;
  }).join("") + `<span class="muted" style="width:auto;background:none">紅色＝已被借用，藍色＝你選的時段</span>`;
}

$("#create-building").addEventListener("change", safe(async () => { await loadCreateRooms(); await refreshGrid(); }));
["classroom_id", "event_date", "start_period", "duration"].forEach((n) =>
  createForm[n].addEventListener("change", safe(refreshGrid)));

createForm.addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  try {
    const { event_id } = await api("POST", "/events", formData(createForm));
    toast(`讀書會 #${event_id} 建立成功！`);
  } finally {
    await refreshGrid(); // someone else may have just taken the slot
  }
}));

// ------------------------------------------------------------- history
tabLoaders.history = async () => {
  const h = await api("GET", "/me/history");
  const cols = [
    ["日期", (r) => esc(r.event_date ?? "")],
    ["節次", (r) => esc(periods(r))],
    ["課程", (r) => esc(r.course_name)],
    ["教室", (r) => esc(room(r))],
    ["人數", (r) => `${r.joined} / ${r.user_max}`],
    ["狀態", (r) => badge(r.status)],
  ];
  table($("#held-table"), h.held, [...cols,
    ["", (r) => `<button class="small" data-event="${r.event_id}">詳細資訊</button>`]],
    "你還沒有發起過讀書會。");
  table($("#joined-table"), h.joined, [...cols,
    ["我的狀態", (r) => badge(r.my_status)],
    ["", (r) => `<button class="small" data-event="${r.event_id}">詳細資訊</button>`]],
    "你還沒有參加過讀書會。");
};

// --------------------------------------------------------- find course
const courseCols = [
  ["編號", (r) => r.course_id],
  ["課程", (r) => esc(r.course_name)],
  ["授課教師", (r) => esc(r.instructor_name)],
  ["開課系所", (r) => esc(r.department_name ?? "")],
  ["上課時間", (r) => esc(r.lecture_time)],
  ["進行中讀書會", (r) => r.ongoing_events],
];
$("#courses-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  const rows = await api("GET", "/courses?" + new URLSearchParams(formData(e.target)));
  table($("#courses-table"), rows, courseCols);
}));

// -------------------------------------------------------- reservations
tabLoaders.reservations = async () => {
  const f = $("#reservations-form");
  if (!f.date.value) f.date.value = today();
  if (!$("#reservations-building").options.length) await fillBuildings($("#reservations-building"), true);
};
$("#reservations-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  const rows = await api("GET", "/reservations?" + new URLSearchParams(formData(e.target)));
  table($("#reservations-table"), rows, [
    ["建築物", (r) => esc(r.building_name)],
    ["教室", (r) => esc(r.room_name)],
    ["已借用節次", (r) => esc(r.periods.join(", "))],
  ], "這天沒有任何借用。");
}));

// -------------------------------------------------------------- profile
tabLoaders.profile = async () => {
  const me = await api("GET", "/me");
  $("#profile-info").textContent = `User ID ${me.user_id} · ${me.user_name} · ${me.email} · 身分：${me.roles.map(roleName).join("、")}`;
};
$("#profile-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  const me = await api("PATCH", "/me", formData(e.target));
  const s = getSession(); s.user.user_name = me.user_name; setSession(s);
  $("#who-name").textContent = `${me.user_name} (#${me.user_id})`;
  e.target.reset();
  toast("個人資料已更新。");
  await tabLoaders.profile();
}));

// ======================================================== admin: courses
let lastAdminCourseQuery = null;
async function loadAdminCourses(params = lastAdminCourseQuery) {
  if (!params) return;
  lastAdminCourseQuery = params;
  const rows = await api("GET", "/admin/courses?" + new URLSearchParams(params));
  table($("#admin-courses-table"), rows, [...courseCols,
    ["狀態", (r) => badge(r.status)],
    ["", (r) => r.status === "Active"
      ? `<button class="small secondary" data-edit-course="${r.course_id}">修改上課時間</button>
         <button class="small danger" data-remove-course="${r.course_id}">移除</button>` : ""],
  ]);
}
$("#admin-courses-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  await loadAdminCourses(formData(e.target));
}));
$("#admin-courses-table").addEventListener("click", safe(async (e) => {
  const { editCourse, removeCourse } = e.target.dataset;
  if (editCourse) {
    const t = prompt("新的上課時間（例如 二2,3,4）：");
    if (!t) return;
    await api("PATCH", `/admin/courses/${editCourse}`, { lecture_time: t });
    toast("課程已更新。");
  } else if (removeCourse) {
    if (!confirm("確定要移除這門課程嗎？既有的讀書會會保留。")) return;
    await api("DELETE", `/admin/courses/${removeCourse}`);
    toast("課程已移除（軟刪除）。");
  } else return;
  await loadAdminCourses();
}));
$("#add-course-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  const { course_id } = await api("POST", "/admin/courses", formData(e.target));
  e.target.reset();
  toast(`已新增課程 #${course_id}。`);
}));
$("#upload-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  const { imported } = await api("POST", "/admin/courses/upload", new FormData(e.target));
  e.target.reset();
  toast(`已匯入 ${imported} 門課程。`);
}));

// ===================================================== admin: classrooms
let lastAdminRoomQuery = null;
tabLoaders["admin-classrooms"] = async () => {
  if (!$("#admin-building").options.length) await fillBuildings($("#admin-building"), true);
};
async function loadAdminRooms(params = lastAdminRoomQuery) {
  if (!params) return;
  lastAdminRoomQuery = params;
  const rows = await api("GET", "/admin/classrooms?" + new URLSearchParams(params));
  table($("#admin-classrooms-table"), rows, [
    ["編號", (r) => r.classroom_id],
    ["建築物", (r) => esc(r.building_name)],
    ["教室", (r) => esc(r.room_name)],
    ["樓層", (r) => esc(r.floor_number ?? "")],
    ["容納人數", (r) => r.capacity_size],
    ["狀態", (r) => badge(r.status)],
    ["", (r) => r.status === "Active"
      ? `<button class="small secondary" data-edit-room="${r.classroom_id}">修改容納人數</button>
         <button class="small danger" data-remove-room="${r.classroom_id}">移除</button>` : ""],
  ]);
}
$("#admin-classrooms-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  await loadAdminRooms(formData(e.target));
}));
$("#admin-classrooms-table").addEventListener("click", safe(async (e) => {
  const { editRoom, removeRoom } = e.target.dataset;
  if (editRoom) {
    const c = prompt("新的容納人數：");
    if (!c) return;
    await api("PATCH", `/admin/classrooms/${editRoom}`, { capacity_size: c });
    toast("教室已更新。");
  } else if (removeRoom) {
    if (!confirm("確定要移除這間教室嗎？移除後就不能再借用，過去的借用紀錄會保留。")) return;
    const r = await api("DELETE", `/admin/classrooms/${removeRoom}`);
    toast(`教室已移除。仍有 ${r.future_events_affected} 場尚未舉行的讀書會使用這間教室，請通知發起人。`);
  } else return;
  await loadAdminRooms();
}));
$("#add-classroom-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  const { classroom_id } = await api("POST", "/admin/classrooms", formData(e.target));
  e.target.reset();
  buildingsCache = null;
  toast(`已新增教室 #${classroom_id}。`);
}));

// ========================================================== admin: users
async function loadAdminUser(id) {
  const r = await api("GET", `/admin/users/${id}`);
  const u = r.user;
  const el = $("#admin-user-result");
  el.innerHTML = `
    <dl>
      <dt>User ID</dt><dd>${u.user_id}</dd>
      <dt>名稱</dt><dd>${esc(u.user_name)}</dd>
      <dt>電子郵件</dt><dd>${esc(u.email)}</dd>
      <dt>身分</dt><dd>${esc(u.roles.map(roleName).join("、"))}</dd>
    </dl>
    <form id="admin-edit-user" class="row">
      <input name="user_name" placeholder="新的名稱">
      <input name="email" type="email" placeholder="新的電子郵件">
      <input name="password" placeholder="新的密碼">
      <button>更新使用者資料</button>
    </form>
    <h3>發起的讀書會（${r.held.length}）</h3><div id="au-held"></div>
    <h3>參加的讀書會（${r.joined.length}）</h3><div id="au-joined"></div>`;
  const cols = [
    ["讀書會", (x) => `<button class="small secondary" data-event="${x.event_id}">#${x.event_id}</button>`],
    ["日期", (x) => esc(x.event_date ?? "")],
    ["課程", (x) => esc(x.course_name)],
    ["人數", (x) => `${x.joined} / ${x.user_max}`],
    ["狀態", (x) => badge(x.status)],
  ];
  table($("#au-held"), r.held, cols);
  table($("#au-joined"), r.joined, [...cols, ["參與狀態", (x) => badge(x.my_status)]]);
  $("#admin-edit-user").addEventListener("submit", safe(async (e) => {
    e.preventDefault();
    await api("PATCH", `/admin/users/${id}`, formData(e.target));
    toast("使用者資料已更新。");
    await loadAdminUser(id);
  }));
}
$("#admin-user-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  await loadAdminUser(formData(e.target).user_id.trim());
}));

// ========================================================= admin: events
$("#admin-events-form").addEventListener("submit", safe(async (e) => {
  e.preventDefault();
  const rows = await api("GET", "/admin/events?" + new URLSearchParams(formData(e.target)));
  table($("#admin-events-table"), rows, [
    ["讀書會", (r) => `<button class="small secondary" data-event="${r.event_id}">#${r.event_id}</button>`],
    ["日期", (r) => esc(r.event_date ?? "")],
    ["節次", (r) => esc(periods(r))],
    ["課程", (r) => esc(r.course_name)],
    ["發起人", (r) => esc(r.owner_name)],
    ["教室", (r) => esc(room(r))],
    ["人數", (r) => `${r.joined} / ${r.user_max}`],
    ["狀態", (r) => badge(r.status)],
  ]);
}));

// ----------------------------------------------------------------- boot
getSession() ? showApp() : showAuth();
