"use strict";

const $ = (id) => document.getElementById(id);
const localDate = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
const state = {
  data: null,
  signature: "",
  selected: null,
  request: 0,
  loading: null,
  checkingToday: false,
  seen: null,
  seenDate: null,
  unread: new Set(),
  filesOpen: false,
  fileRequest: 0,
};
const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
};
const messageKey = (chat, message) =>
  `${chat.username}\u0000${message.ts}\u0000${message.id}`;
const chatsOf = (data) => (Array.isArray(data?.chats) ? data.chats : []);
const messagesOf = (chat) =>
  Array.isArray(chat.messages) ? chat.messages : [];
const currentDate = () => $("date").value;

// Accept only this service's media route, never arbitrary links from message content.
function mediaUrl(value) {
  if (typeof value !== "string" || !/^\.\/media\/[A-Za-z0-9_-]+$/.test(value))
    return null;
  const url = new URL(value, location.href);
  return url.origin === location.origin ? url.href : null;
}
function updateTitle() {
  document.title = `${state.unread.size ? `(${state.unread.size}) ` : ""}微信消息 · Daily Pilot`;
  const banner = $("new-messages");
  banner.textContent = state.unread.size
    ? `今日 ${state.unread.size} 条新消息`
    : "";
  banner.hidden = !state.unread.size;
}
function setNotice(text, kind = "") {
  const n = $("notice");
  n.textContent = text;
  n.hidden = !text;
  n.className = `notice ${kind}`;
}
function render() {
  const data = state.data;
  const chats = chatsOf(data);
  const query = $("search").value.trim().toLocaleLowerCase();
  const matchText = (value) =>
    String(value || "")
      .toLocaleLowerCase()
      .includes(query);
  const matches = (chat) =>
    !query ||
    matchText(chat.display_name) ||
    matchText(chat.username) ||
    messagesOf(chat).some((m) => matchText(m.text) || matchText(m.sender));
  const visible = chats.filter(matches);
  const list = $("chats");
  list.replaceChildren();
  $("chat-count").textContent = `${visible.length} 个`;
  const addChat = (title, detail, selected, click, unread) => {
    const button = el("button", `chat-item${selected ? " active" : ""}`);
    button.type = "button";
    const head = el("span", "chat-name", title);
    button.append(head);
    if (unread) button.append(el("span", "unread-dot", "新"));
    button.append(el("span", "chat-detail", detail));
    button.addEventListener("click", click);
    list.append(button);
  };
  addChat(
    "全部会话",
    `${chats.length} 个会话`,
    state.selected === null,
    () => {
      state.selected = null;
      state.unread.clear();
      updateTitle();
      render();
    },
    state.unread.size > 0,
  );
  visible.forEach((chat) => {
    const items = messagesOf(chat);
    const last = items[items.length - 1];
    const hasUnread = items.some((m) => state.unread.has(messageKey(chat, m)));
    addChat(
      chat.display_name || chat.username || "未命名会话",
      last?.text || (last ? "查看消息" : "暂无消息"),
      state.selected === chat.username,
      () => {
        state.selected = chat.username;
        items.forEach((m) => state.unread.delete(messageKey(chat, m)));
        updateTitle();
        render();
      },
      hasUnread,
    );
  });
  const selectedChat = chats.find((c) => c.username === state.selected);
  $("conversation-title").textContent = selectedChat
    ? selectedChat.display_name || selectedChat.username
    : "全部会话";
  $("conversation-subtitle").textContent = data
    ? `${data.date}${data.partial ? " · 部分消息暂不可用" : ""}`
    : "";
  const area = $("messages");
  area.replaceChildren();
  if (!data) {
    area.append(el("p", "empty", "还没有可显示的消息。"));
    return;
  }
  const target =
    state.selected === null ? visible : selectedChat ? [selectedChat] : [];
  let count = 0;
  target.forEach((chat) => {
    const chatMatches =
      query && (matchText(chat.display_name) || matchText(chat.username));
    const items = messagesOf(chat).filter(
      (m) => !query || chatMatches || matchText(m.text) || matchText(m.sender),
    );
    if (!items.length) return;
    if (state.selected === null)
      area.append(
        el(
          "h3",
          "group-heading",
          chat.display_name || chat.username || "未命名会话",
        ),
      );
    items.forEach((m) => {
      count++;
      const row = el(
        "article",
        `message${m.from_me ? " mine" : ""}${state.unread.has(messageKey(chat, m)) ? " is-new" : ""}`,
      );
      const meta = el("div", "message-meta");
      meta.append(
        el(
          "span",
          "sender",
          m.from_me ? "我" : m.sender || chat.display_name || "对方",
        ),
        el("time", "", m.time || ""),
      );
      if (state.unread.has(messageKey(chat, m)))
        meta.append(el("span", "new-label", "新消息"));
      row.append(meta);
      if (m.text) row.append(el("div", "message-text", m.text));
      const media = Array.isArray(m.media) ? m.media : [];
      media.forEach((file) => {
        const url = mediaUrl(file.url);
        const box = el("div", "media");
        if (file.kind === "image" && url) {
          const link = el("a", "image-link");
          link.href = url;
          link.target = "_blank";
          link.rel = "noopener";
          const img = el("img");
          img.src = url;
          img.alt = file.name || "微信图片";
          img.loading = "lazy";
          link.append(img);
          box.append(link);
        } else if (url) {
          const link = el("a", "file-link", file.name || "下载附件");
          link.href = url;
          link.download = file.name || "";
          box.append(link);
        } else if (file.kind === "image")
          box.append(
            el(
              "p",
              "media-hint",
              "在电脑微信打开大图并点「保存」，然后到下方「已保存的图片」查看。",
            ),
          );
        else
          box.append(
            el(
              "p",
              "media-hint",
              `${file.name || "附件"}。在电脑微信下载后，可打开下方的附件列表。`,
            ),
          );
        row.append(box);
      });
      if (!m.text && !media.length)
        row.append(
          el("div", "message-text muted", m.kind ? `[${m.kind}]` : "[消息]"),
        );
      area.append(row);
    });
  });
  if (!count)
    area.append(
      el(
        "p",
        "empty",
        query ? "没有找到匹配的消息。" : "这一天没有可显示的消息。",
      ),
    );
}
function recordIncoming(data) {
  const received = new Set();
  chatsOf(data).forEach((chat) =>
    messagesOf(chat).forEach((message) => {
      if (!message.from_me) received.add(messageKey(chat, message));
    }),
  );
  if (state.seen && state.seenDate === data.date) {
    received.forEach((key) => {
      if (!state.seen.has(key)) state.unread.add(key);
    });
  } else {
    state.unread.clear();
  }
  state.seen = received;
  state.seenDate = data.date;
}
async function checkToday() {
  const date = localDate();
  if (currentDate() === date) {
    await loadMessages();
    return;
  }
  if (state.checkingToday) return;
  state.checkingToday = true;
  try {
    const response = await fetch(
      `./api/messages?date=${encodeURIComponent(date)}`,
      { cache: "no-store" },
    );
    const data = await response.json();
    if (
      response.ok &&
      data.ok &&
      data.date === date &&
      currentDate() !== date
    ) {
      recordIncoming(data);
      updateTitle();
    }
  } catch (_) {
    // A later refresh can retry without replacing the history view.
  } finally {
    state.checkingToday = false;
  }
}
async function loadMessages() {
  const date = currentDate();
  if (!date || state.loading === date) return;
  state.loading = date;
  const request = ++state.request;
  $("status").textContent = "正在读取消息";
  try {
    const response = await fetch(
      `./api/messages?date=${encodeURIComponent(date)}`,
      { cache: "no-store" },
    );
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || "读取失败");
    if (request !== state.request) return;
    if (data.date !== date || !Array.isArray(data.chats))
      throw new Error("返回的数据不完整");
    if (date === localDate()) recordIncoming(data);
    const signature = JSON.stringify(data);
    state.data = data;
    if (
      state.selected !== null &&
      !chatsOf(data).some((c) => c.username === state.selected)
    )
      state.selected = null;
    $("status").textContent =
      `更新于 ${new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })}`;
    setNotice(
      data.partial ? "部分消息暂时无法读取，显示的是目前能读取到的内容。" : "",
    );
    updateTitle();
    if (signature !== state.signature) {
      state.signature = signature;
      render();
    }
  } catch (error) {
    if (request !== state.request) return;
    $("status").textContent = "连接出现问题";
    setNotice(
      `无法读取 ${date} 的消息，请检查本机服务后重试。${state.data ? ` 当前仍显示 ${state.data.date} 的上次结果。` : ""}`,
      "error",
    );
    if (!state.data) render();
  } finally {
    if (request === state.request) state.loading = null;
  }
}
async function loadFiles() {
  if (!state.filesOpen || !currentDate()) return;
  const date = currentDate();
  const request = ++state.fileRequest;
  const target = $("files");
  target.replaceChildren(el("p", "muted", "正在读取附件…"));
  try {
    const response = await fetch(
      `./api/files?date=${encodeURIComponent(date)}`,
      { cache: "no-store" },
    );
    const data = await response.json();
    if (!response.ok || !data.ok || !Array.isArray(data.files))
      throw new Error("failed");
    if (request !== state.fileRequest || !state.filesOpen) return;
    target.replaceChildren();
    data.files.forEach((file) => {
      const url = mediaUrl(file.url);
      if (!url) return;
      const a = el("a", "file-link", file.name || "下载附件");
      a.href = url;
      a.download = file.name || "";
      target.append(a);
    });
    if (!target.childElementCount)
      target.append(el("p", "muted", "这个月没有找到可下载的附件。"));
    if (Array.isArray(data.images) || typeof data.saved_dir === "string") {
      const saved = el("div", "saved-images");
      saved.append(el("h3", "", "已保存的图片"));
      if (typeof data.saved_dir === "string" && data.saved_dir) {
        saved.append(el("p", "saved-dir", `保存目录：${data.saved_dir}`));
        saved.append(
          el(
            "p",
            "",
            "在微信中打开图片预览，选择「保存」并存入此目录，再刷新查看。",
          ),
        );
      }
      let imageCount = 0;
      (Array.isArray(data.images) ? data.images : []).forEach((file) => {
        const url = mediaUrl(file.url);
        if (!url) return;
        const link = el("a", "file-link", file.name || "查看图片");
        link.href = url;
        link.target = "_blank";
        link.rel = "noopener";
        saved.append(link);
        imageCount++;
      });
      if (!imageCount) saved.append(el("p", "muted", "还没有已保存的图片。"));
      target.append(saved);
    }
  } catch (_) {
    if (request === state.fileRequest && state.filesOpen)
      target.replaceChildren(
        el("p", "media-hint", "暂时无法读取附件，请稍后重试。"),
      );
  }
}
function changeDate() {
  loadMessages();
  if (state.filesOpen) loadFiles();
}
$("date").value = localDate();
$("date").addEventListener("change", changeDate);
function showToday() {
  $("date").value = localDate();
  state.selected = null;
  if (state.data?.date === currentDate()) render();
  changeDate();
}
$("today").addEventListener("click", showToday);
$("new-messages").addEventListener("click", showToday);
function shiftDay(days) {
  const date = currentDate();
  if (!date) return;
  const d = new Date(`${date}T12:00:00`);
  d.setDate(d.getDate() + days);
  $("date").value =
    `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  changeDate();
}
$("previous").addEventListener("click", () => shiftDay(-1));
$("next").addEventListener("click", () => shiftDay(1));
$("refresh").addEventListener("click", () => {
  loadMessages();
  if (state.filesOpen) loadFiles();
});
$("search").addEventListener("input", render);
$("files-toggle").addEventListener("click", () => {
  state.filesOpen = !state.filesOpen;
  $("files").hidden = !state.filesOpen;
  $("files-toggle").setAttribute("aria-expanded", String(state.filesOpen));
  $("files-toggle").textContent = state.filesOpen ? "收起附件" : "查看附件";
  if (state.filesOpen) loadFiles();
  else state.fileRequest++;
});
loadMessages();
setInterval(checkToday, 15000);
