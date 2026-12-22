// Draws whatever state the Python engine sends, and sends the user's actions back.
const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => document.querySelectorAll(selector);

const NAMES = { planner: 'Planner', coder: 'Coder', reviewer: 'Reviewer', you: 'You' };
const WORKING = { planner: 'Planner is planning', coder: 'Coder is writing', reviewer: 'Reviewer is checking' };

let socket;
let state = null;
let loader = null;
let loaderFor = '';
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
}

function renderMessages() {
  const box = $('#messages');
  const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  box.replaceChildren(...state.messages.map((message) => {
    const el = make('div', `msg ${message.who}`);
    if (NAMES[message.who]) el.append(make('b', '', NAMES[message.who]));
    el.append(message.text);
    return el;
  }));
  if (atEnd) box.scrollTop = box.scrollHeight;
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
  const key = working ? `${working} ${state.calls}` : '';
  if (key !== loaderFor) {
    if (loader) status === 'stopped' ? loader.error() : loader.done();
    loader = null;
    loaderFor = key;
    if (working) {
      loader = createLatticeLoader(WORKING[working]);
      $('#status').replaceChildren(loader.el);
    }
  }
  const active = status === 'running' || status === 'pausing';
  const waiting = state.tasks.some((task) => task.state !== 'done');
  const canResume = status === 'paused' || (status === 'stopped' && state.goal) || (status === 'idle' && waiting);
  $('#pause').textContent = status === 'pausing' ? 'Pausing...' : canResume ? 'Resume' : 'Pause';
  $('#pause').disabled = status === 'pausing' || !(active || canResume);
  $('#stop').disabled = !(active || status === 'paused');
}

function show(view) {
  $('#home').hidden = view === 'work';
  $('#work').hidden = view !== 'work';
  $('.frame').classList.toggle('working', view === 'work');
}

// Home
$('#composer').onsubmit = async (event) => {
  event.preventDefault();
  const text = $('#prompt').value.trim();
  if (!text) { $('#prompt').focus(); return; }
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
    $('#agentFields').replaceChildren(...(state?.agents || []).map((agent) => {
      const label = make('label', '', NAMES[agent.name]);
      label.append(make('small', '', `${agent.provider} · ${agent.model}`));
      const area = make('textarea');
      area.rows = 3;
      area.name = agent.name;
      area.value = agent.instructions;
      label.append(area);
      return label;
    }));
  }
  document.getElementById(id).showModal();
}
$('#agentsForm').onsubmit = () => {
  $$('#agentFields textarea').forEach((area) => send('save_agent', { name: area.name, text: area.value }));
};
$('#folderDialog form').onsubmit = () => {
  const text = $('#folder').value.trim();
  if (text && text !== state?.folder) send('set_folder', { text });
};

$$('[data-view]').forEach((button) => { button.onclick = () => show(button.dataset.view); });
$$('[data-open]').forEach((button) => { button.onclick = () => openDialog(button.dataset.open); });
$$('[data-tab]').forEach((button) => {
  button.onclick = () => {
    $$('[data-tab]').forEach((b) => b.classList.toggle('on', b === button));
    $$('.panel').forEach((p) => p.classList.toggle('on', p.classList.contains(button.dataset.tab)));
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
$('#pause').onclick = () => send($('#pause').textContent === 'Resume' ? 'resume' : 'pause');
$('#stop').onclick = () => send('stop');
$('#undo').onclick = () => send('undo');

connect();
setTimeout(() => document.documentElement.classList.remove('anim'), 2600);
