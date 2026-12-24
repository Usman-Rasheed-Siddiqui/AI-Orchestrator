// Draws whatever state the Python engine sends, and sends the user's actions back.
const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => document.querySelectorAll(selector);

const NAMES = { planner: 'Planner', coder: 'Coder', reviewer: 'Reviewer', you: 'You' };
const COLORS = ['#F8B285', '#b9a5e8', '#8fd6b5', '#8ec5f0', '#f0a6c0', '#e3d083'];
const HEADLINES = {
  build: ['Describe a project. Your agents build it.', 'Build a to-do app with login and a dark theme...'],
  talk: ['Ask anything. Your agents talk it through.', 'Is solar power worth it for a home in Karachi?'],
};
const WORKING = { planner: 'Planner is planning', coder: 'Coder is writing', reviewer: 'Reviewer is checking' };

let socket;
let state = null;
let mode = 'build';
let selectedFile = '';
const drawn = {};

function make(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function notice(text) {
  $('#notice').textContent = text;
  $('#notice').hidden = !text;
}

function send(action, data = {}) {
  if (socket?.readyState !== WebSocket.OPEN) { notice('Not connected. Is the program still running?'); return false; }
  notice('');
  socket.send(JSON.stringify({ action, ...data }));
  return true;
}

const title = (name) => NAMES[name] || name.split('-').map((word) => word[0].toUpperCase() + word.slice(1)).join(' ');

// Shows who is working in a box. `key` changes with every turn.
function makeStatus(box) {
  let loader = null;
  let shown = '';
  return (key, label, stopped) => {
    if (key === shown) return;
    if (loader) stopped ? loader.error() : loader.done();
    loader = null;
    shown = key;
    if (key) {
      loader = createLatticeLoader(label);
      $(box).replaceChildren(loader.el);
    }
  };
}
const buildStatus = makeStatus('#status');
const talkStatus = makeStatus('#talkStatus');

// A themed yes/no question. Resolves to true only if the user presses the main button.
function ask({ title, text, detail = '', yes }) {
  const dialog = $('#askDialog');
  if (dialog.open) return Promise.resolve(false);
  $('#askTitle').textContent = title;
  $('#askText').textContent = text;
  $('#askDetail').textContent = detail;
  $('#askYes').textContent = yes;
  dialog.showModal();
  return new Promise((resolve) => {
    // Answer on the click itself: the close event can arrive late, after another question has opened.
    dialog.querySelector('form').onsubmit = (event) => resolve(event.submitter?.value === 'yes');
    dialog.oncancel = () => resolve(false);
    dialog.onclose = () => { if (!dialog.open) resolve(false); };
  });
}

async function offerFolder(path) {
  const create = await ask({
    title: 'Create this folder?',
    text: 'It does not exist yet. Your agents will work inside it.',
    detail: path,
    yes: 'Create folder',
  });
  if (create) send('set_folder', { text: path, create: true });
}

function connect() {
  socket = new WebSocket(`ws://${location.host}/ws`);
  socket.onopen = () => notice('');
  socket.onmessage = (event) => {
    const data = JSON.parse(event.data);
    if (data.error) notice(data.error);
    if (data.added) $('#newAgentForm').reset();      // kept if the name was refused
    if (data.missing_folder) offerFolder(data.missing_folder);
    if (data.tasks) { state = data; render(); }
  };
  socket.onclose = () => { notice('Not connected. Trying again...'); setTimeout(connect, 2000); };
}

// Redraw a part only when its data changed, so typing is not interrupted.
function changed(name, value) {
  const text = JSON.stringify(value);
  if (drawn[name] === text) return false;
  drawn[name] = text;
  return true;
}

function render() {
  if (changed('messages', state.messages)) renderMessages();
  if (changed('tasks', state.tasks)) renderTasks();
  if (changed('files', state.files)) renderFiles();
  $('#folderLabel').textContent = `Folder: ${state.folder.split(/[\\/]/).pop()}`;
  $('#folderLabel').parentElement.title = state.folder;
  renderStatus();
  renderTalk();
}

// Fill a chat box, staying at the newest message unless the user scrolled up.
function fillChat(box, items) {
  const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  box.replaceChildren(...items);
  if (atEnd) box.scrollTop = box.scrollHeight;
}

function renderMessages() {
  fillChat($('#messages'), state.messages.map((message) => {
    const el = make('div', `msg ${message.who}`);
    if (NAMES[message.who]) el.append(make('b', '', NAMES[message.who]));
    el.append(message.text);
    return el;
  }));
}

function renderTalk() {
  const { talk } = state;
  const color = (name) => COLORS[talk.agents.findIndex((agent) => agent.name === name) % COLORS.length] || '#c8c8cb';
  if (changed('talk', [talk.messages, talk.agents])) {
    const items = talk.messages.map((message, index) => {
      const el = make('div', message.who === 'system' ? 'msg system' : message.who === 'you' ? 'msg you' : 'msg');
      if (message.who === 'system') { el.append(message.text); return el; }
      const name = make('b', '', title(message.who));
      if (message.who !== 'you') name.style.color = color(message.who);
      name.append(make('small', '', ` to ${message.to === 'you' ? 'you' : title(message.to)}`));
      // Models like **bold** even when told not to use it.
      el.append(name, ...message.text.split(/\*\*(.+?)\*\*/).map((part, i) => (i % 2 ? make('strong', '', part) : part)));
      if (message.who === 'you') return el;
      const links = make('div', 'extras');
      if (message.sources) links.append(make('span', '', 'Pages found:'));
      (message.sources || []).forEach((page) => {
        const link = make('a', '', page.title);
        if (/^https?:/.test(page.url)) link.href = page.url;
        link.title = page.url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        links.append(link);
      });
      if (message.to === 'you') {
        const save = make('button', '', 'Save as file');
        save.onclick = () => send('talk_save', { index });
        links.append(save);
      }
      if (links.children.length) el.append(links);
      return el;
    });
    if (!items.length) items.push(make('p', 'empty', 'Chat about anything, or give the team a question to look into. You can join in at any time.'));
    fillChat($('#talkMessages'), items);
  }
  if (changed('team', [talk.agents, talk.working])) {
    $('#team').replaceChildren(...talk.agents.map((agent) => {
      const item = make('li', agent.name === talk.working ? 'active' : '');
      const name = make('b', '', title(agent.name));
      name.style.color = color(agent.name);
      const meta = make('div', 'meta');
      const actions = make('span');
      const mention = make('button', '', 'Ask');
      mention.onclick = () => {
        $('#talkText').value = `@${agent.name} ${$('#talkText').value}`;
        $('#talk [data-tab="chat"]').click();
        $('#talkText').focus();
      };
      const remove = make('button', '', 'Remove');
      remove.disabled = talk.agents.length === 1;
      remove.onclick = async () => {
        if (await ask({
          title: `Remove ${title(agent.name)}?`,
          text: 'This deletes the file with its instructions. What it said stays in the chat.',
          detail: `agents/talk/${agent.name}.md`,
          yes: 'Remove agent',
        })) send('talk_remove_agent', { name: agent.name });
      };
      actions.append(mention, remove);
      meta.append(make('span', '', agent.internet ? 'Uses the internet' : ''), actions);
      item.append(name, make('p', '', agent.about || agent.instructions), meta);
      return item;
    }));
  }
  if (changed('folder', state.folder)) $('#saveNotes').disabled = true;     // edits belonged to the old folder
  // Leave the notes alone while the user has unsaved edits.
  if ($('#saveNotes').disabled && $('#notes').value !== talk.notes) $('#notes').value = talk.notes;
  const { working } = talk;
  const label = working === 'memory' ? 'Updating the shared memory' : working && `${title(working)} is thinking`;
  talkStatus(working && `${working} ${talk.turns}`, label, talk.status === 'stopped');
  $('#talkStop').disabled = talk.status !== 'running';
  $('#newChat').disabled = !talk.messages.length;
}

function renderTasks() {
  $('#taskList').replaceChildren(...state.tasks.map((task, index) => {
    const item = make('li', task.state);
    const input = make('input');
    input.value = task.title;
    input.setAttribute('aria-label', 'Task title');
    input.onchange = () => send('edit_task', { id: task.id, text: input.value });
    const up = make('button', '', '↑');
    up.title = 'Move up';
    up.disabled = index === 0;
    up.onclick = () => send('move_up', { id: task.id });
    const remove = make('button', '', 'Delete');
    remove.onclick = () => send('delete_task', { id: task.id });
    const actions = make('span');
    actions.append(up, remove);
    const meta = make('div', 'meta');
    meta.append(make('span', '', { waiting: 'Waiting', active: 'In progress', done: 'Approved' }[task.state]), actions);
    item.append(input, meta);
    return item;
  }));
  const done = state.tasks.filter((task) => task.state === 'done').length;
  $('#progress').textContent = `${done} of ${state.tasks.length} done`;
}

function renderFiles() {
  $('#fileList').replaceChildren(...state.files.map((file) => {
    const item = make('li');
    const button = make('button', file.name === selectedFile ? 'on' : '', file.name);
    button.onclick = () => { selectedFile = file.name; renderFiles(); };
    item.append(button);
    return item;
  }));
  const file = state.files.find((f) => f.name === selectedFile);
  $('#diff').textContent = file ? file.diff : 'Select a file to see what changed.';
  $('#undo').disabled = !state.files.length;
}

function renderStatus() {
  const { status, working } = state;
  buildStatus(working && `${working} ${state.calls}`, WORKING[working], status === 'stopped');
  const active = status === 'running' || status === 'pausing';
  const waiting = state.tasks.some((task) => task.state !== 'done');
  const canResume = status === 'paused' || (status === 'stopped' && state.goal) || (status === 'idle' && waiting);
  $('#pause').textContent = status === 'pausing' ? 'Pausing...' : canResume ? 'Resume' : 'Pause';
  $('#pause').disabled = status === 'pausing' || !(active || canResume);
  $('#stop').disabled = !(active || status === 'paused');
}

function show(view) {
  ['home', 'work', 'talk'].forEach((id) => { $(`#${id}`).hidden = id !== view; });
  $('.frame').classList.toggle('working', view !== 'home');
  if (view === 'talk') $('#talkMessages').scrollTop = $('#talkMessages').scrollHeight;
}

function setMode(next) {
  mode = next;
  [$('#headline').textContent, $('#prompt').placeholder] = HEADLINES[mode];
  $$('[data-mode]').forEach((button) => button.setAttribute('aria-pressed', button.dataset.mode === mode));
}

// Home
$('#composer').onsubmit = async (event) => {
  event.preventDefault();
  const text = $('#prompt').value.trim();
  if (!text) { $('#prompt').focus(); return; }
  if (mode === 'talk') {
    if (send('talk_say', { text })) { $('#prompt').value = ''; show('talk'); }
    return;
  }
  if (['running', 'pausing', 'paused'].includes(state?.status) && !await ask({
    title: 'Start a new project?',
    text: 'This stops the current run and clears its chat and undo history. Files already written stay.',
    yes: 'Start new project',
  })) return;
  if (send('start', { text })) { $('#prompt').value = ''; show('work'); }
};
$('#prompt').onkeydown = (event) => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); $('#composer').requestSubmit(); }
};
$('#upload').onclick = () => $('#file').click();
$('#file').onchange = async () => {
  const picked = $('#file').files[0];
  if (picked) $('#prompt').value = await picked.text();
  $('#file').value = '';
};
$('#getStarted').onclick = () => { show('home'); $('#prompt').focus(); };

// Dialogs
function openDialog(id) {
  if (id === 'folderDialog') $('#folder').value = state?.folder || '';
  if (id === 'agentsDialog') {
    const fields = (heading, agents, action) => [make('h3', '', heading), ...agents.map((agent) => {
      const label = make('label', '', title(agent.name));
      label.append(make('small', '', `${agent.provider} · ${agent.model}`));
      const area = make('textarea');
      area.rows = 3;
      area.name = agent.name;
      area.defaultValue = agent.instructions;
      area.dataset.action = action;
      label.append(area);
      const box = make('input');
      box.type = 'checkbox';
      box.defaultChecked = agent.internet;
      const toggle = make('label', 'check');
      toggle.append(box, 'Can use the internet');
      const row = make('div', 'agent');
      row.append(label, toggle);
      return row;
    })];
    $('#agentFields').replaceChildren(
      ...fields('Build', state?.agents || [], 'save_agent'),
      ...fields('Talk & research', state?.talk.agents || [], 'talk_save_agent'),
    );
  }
  document.getElementById(id).showModal();
}
$('#agentsForm').onsubmit = () => {
  $$('#agentFields .agent').forEach((row) => {
    const area = row.querySelector('textarea');
    const box = row.querySelector('input');
    if (area.value !== area.defaultValue || box.checked !== box.defaultChecked) {
      send(area.dataset.action, { name: area.name, text: area.value, internet: box.checked });
    }
  });
};
$('#agentCancel').onclick = () => $('#newAgentDialog').close();
$('#newAgentForm').onsubmit = () => {
  send('talk_add_agent', {
    name: $('#agentName').value, text: $('#agentJob').value, internet: $('#agentInternet').checked,
  });
};
$('#folderDialog form').onsubmit = () => {
  const text = $('#folder').value.trim();
  if (text && text !== state?.folder) send('set_folder', { text });
};

$$('[data-view]').forEach((button) => { button.onclick = () => show(button.dataset.view); });
$$('[data-open]').forEach((button) => { button.onclick = () => openDialog(button.dataset.open); });
$$('[data-tab]').forEach((button) => {
  button.onclick = () => {
    const view = button.closest('main');
    view.querySelectorAll('[data-tab]').forEach((b) => b.classList.toggle('on', b === button));
    view.querySelectorAll('.panel').forEach((p) => p.classList.toggle('on', p.classList.contains(button.dataset.tab)));
  };
});

// Workspace
function submitText(form, input, action) {
  $(form).onsubmit = (event) => {
    event.preventDefault();
    const text = $(input).value.trim();
    if (text && send(action, { text })) $(input).value = '';
  };
}
submitText('#addTask', '#newTask', 'add_task');
submitText('#say', '#sayText', 'say');
submitText('#talkSay', '#talkText', 'talk_say');
$('#pause').onclick = () => send($('#pause').textContent === 'Resume' ? 'resume' : 'pause');
$('#stop').onclick = () => send('stop');
$('#undo').onclick = () => send('undo');

// Talk
$$('[data-mode]').forEach((button) => { button.onclick = () => { setMode(button.dataset.mode); $('#prompt').focus(); }; });
$('#talkStop').onclick = () => send('talk_stop');
$('#newChat').onclick = () => send('talk_new');
$('#notes').oninput = () => { $('#saveNotes').disabled = false; };
$('#saveNotes').onclick = () => { if (send('talk_notes', { text: $('#notes').value })) $('#saveNotes').disabled = true; };

connect();
setTimeout(() => document.documentElement.classList.remove('anim'), 2600);
