// Mockup only: a scripted run that stands in for the real orchestrator.
const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => document.querySelectorAll(selector);

const NAMES = { planner: 'Planner', coder: 'Coder', reviewer: 'Reviewer', you: 'You', system: '' };
const STEP_MS = 2600;

let tasks = [];
let files = [];        // { name, taskId, text }
let nextId = 1;
let current = null;    // task being worked on
let phase = 'plan';    // plan -> code -> review -> (fix -> recheck)
let timer = null;
let loader = null;
let paused = false;
let stopped = true;
let reviewedOnce = false;

function say(who, text) {
  const box = $('#messages');
  const msg = document.createElement('div');
  msg.className = `msg ${who}`;
  if (NAMES[who]) {
    const name = document.createElement('b');
    name.textContent = NAMES[who];
    msg.append(name);
  }
  msg.append(text);
  box.append(msg);
  box.scrollTop = box.scrollHeight;
}

function show(view) {
  const working = view === 'work';
  $('#home').hidden = working;
  $('#work').hidden = !working;
  $('.frame').classList.toggle('working', working);
}

function addTask(title) {
  const task = { id: nextId++, title, state: 'waiting' };
  tasks.push(task);
  return task;
}

function renderTasks() {
  const list = $('#taskList');
  list.replaceChildren();
  tasks.forEach((task, index) => {
    const item = document.createElement('li');
    item.className = task.state;

    const input = document.createElement('input');
    input.value = task.title;
    input.setAttribute('aria-label', 'Task title');
    input.onchange = () => { task.title = input.value.trim() || task.title; input.value = task.title; };

    const meta = document.createElement('div');
    meta.className = 'meta';
    const state = document.createElement('span');
    state.textContent = { waiting: 'Waiting', active: 'In progress', done: 'Approved' }[task.state];
    const actions = document.createElement('span');
    const up = document.createElement('button');
    up.textContent = '↑';
    up.title = 'Move up';
    up.disabled = index === 0;
    up.onclick = () => { [tasks[index - 1], tasks[index]] = [tasks[index], tasks[index - 1]]; renderTasks(); };
    const remove = document.createElement('button');
    remove.textContent = 'Delete';
    remove.onclick = () => deleteTask(task);
    actions.append(up, remove);
    meta.append(state, actions);

    item.append(input, meta);
    list.append(item);
  });
  const done = tasks.filter((t) => t.state === 'done').length;
  $('#progress').textContent = `${done} of ${tasks.length} done`;
}

function renderFiles() {
  const list = $('#fileList');
  list.replaceChildren();
  files.forEach((file) => {
    const item = document.createElement('li');
    const button = document.createElement('button');
    button.textContent = file.name;
    button.onclick = () => {
      $$('#fileList button').forEach((b) => b.classList.remove('on'));
      button.classList.add('on');
      $('#diff').textContent = file.text;
    };
    item.append(button);
    list.append(item);
  });
  if (!files.length) $('#diff').textContent = 'Select a file to see what changed.';
  $('#undo').disabled = !files.length;
}

function endLoader(ok) {
  if (!loader) return;
  ok ? loader.done() : loader.error();
  loader = null;
}

function halt() {
  clearTimeout(timer);
  endLoader(false);
}

function deleteTask(task) {
  tasks = tasks.filter((t) => t !== task);
  if (task === current) {
    halt();
    current = null;
    say('system', `You cancelled “${task.title}”.`);
    schedule();
  }
  renderTasks();
}

function schedule() {
  if (stopped || paused) return;
  clearTimeout(timer);
  endLoader(true);

  if (!current) {
    current = tasks.find((t) => t.state === 'waiting') || null;
    if (!current) {
      stopped = true;
      say('system', 'All tasks are finished.');
      updateButtons();
      return;
    }
    current.state = 'active';
    phase = 'plan';
    renderTasks();
  }

  const label = {
    plan: 'Planner is planning',
    code: 'Coder is writing',
    review: 'Reviewer is checking',
    fix: 'Coder is fixing',
    recheck: 'Reviewer is checking again',
  }[phase];
  loader = createLatticeLoader(label);
  $('#status').replaceChildren(loader.el);
  timer = setTimeout(finishStep, STEP_MS);
}

function finishStep() {
  const task = current;
  const index = tasks.indexOf(task) + 1;
  const file = `src/task_${task.id}.py`;

  if (phase === 'plan') {
    say('planner', `Task ${index}: ${task.title}. Coder, you can start.`);
    phase = 'code';
  } else if (phase === 'code') {
    files = files.filter((f) => f.name !== file);
    files.push({ name: file, taskId: task.id, text: `+ # ${task.title}\n+ def run(data):\n+     return data` });
    renderFiles();
    say('coder', `Done. I wrote ${file}. Reviewer, your turn.`);
    phase = 'review';
  } else if (phase === 'review' && !reviewedOnce) {
    reviewedOnce = true;
    say('reviewer', 'Empty input is not handled. Coder, please fix it.');
    phase = 'fix';
  } else if (phase === 'fix') {
    const changed = files.find((f) => f.name === file);
    if (changed) changed.text = `+ # ${task.title}\n+ def run(data):\n+     if not data:\n+         raise ValueError("data is empty")\n+     return data`;
    renderFiles();
    say('coder', 'Fixed. Please check again.');
    phase = 'recheck';
  } else {
    say('reviewer', 'Approved. Planner, ready for the next task.');
    task.state = 'done';
    current = null;
    renderTasks();
  }
  schedule();
}

function updateButtons() {
  const canRestart = stopped && tasks.some((t) => t.state === 'waiting');
  $('#pause').textContent = paused || canRestart ? 'Resume' : 'Pause';
  $('#pause').disabled = stopped && !canRestart;
  $('#stop').disabled = stopped;
}

function start(goal) {
  halt();
  tasks = [];
  files = [];
  current = null;
  nextId = 1;
  paused = false;
  stopped = false;
  reviewedOnce = false;
  $('#messages').replaceChildren();
  $('#status').replaceChildren();

  addTask('Set up the project structure');
  addTask('Build the main feature');
  addTask('Add tests and a README');
  say('you', goal);
  say('planner', 'I split this into 3 tasks. You can edit them on the left at any time.');
  show('work');
  renderTasks();
  renderFiles();
  updateButtons();
  schedule();
}

// Home
$('#composer').onsubmit = (event) => {
  event.preventDefault();
  const goal = $('#prompt').value.trim() || $('#prompt').placeholder.replace(/\.\.\.$/, '');
  start(goal);
};
$('#prompt').onkeydown = (event) => {
  if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); $('#composer').requestSubmit(); }
};
$('#uploadChip').onclick = $('#attach').onclick = () => $('#file').click();
$('#file').onchange = async () => {
  const picked = $('#file').files[0];
  if (picked) $('#prompt').value = await picked.text(); // read in the browser only
  $('#file').value = '';
};
$('#getStarted').onclick = () => { show('home'); $('#prompt').focus(); };
$('#folder').onchange = () => { $('#folderLabel').textContent = `Folder: ${$('#folder').value.trim() || 'workspace'}`; };

$$('[data-view]').forEach((button) => { button.onclick = () => show(button.dataset.view); });
$$('[data-open]').forEach((button) => { button.onclick = () => document.getElementById(button.dataset.open).showModal(); });
$$('[data-tab]').forEach((button) => {
  button.onclick = () => {
    $$('[data-tab]').forEach((b) => b.classList.toggle('on', b === button));
    $$('.panel').forEach((p) => p.classList.toggle('on', p.classList.contains(button.dataset.tab)));
  };
});

// Workspace
$('#addTask').onsubmit = (event) => {
  event.preventDefault();
  const title = $('#newTask').value.trim();
  if (!title) return;
  addTask(title);
  $('#newTask').value = '';
  renderTasks();
  if (stopped) { stopped = false; paused = false; updateButtons(); schedule(); }
};

$('#say').onsubmit = (event) => {
  event.preventDefault();
  const text = $('#sayText').value.trim();
  if (!text) return;
  $('#sayText').value = '';
  halt();
  say('you', text);
  const task = addTask(text);
  // Do the requested change right after the current task.
  tasks.splice(tasks.indexOf(task), 1);
  tasks.splice(current ? tasks.indexOf(current) + 1 : tasks.length, 0, task);
  say('planner', 'Understood. I added that to the plan.');
  renderTasks();
  if (stopped) { stopped = false; paused = false; updateButtons(); }
  schedule();
};

$('#pause').onclick = () => {
  if (stopped) { stopped = false; updateButtons(); schedule(); return; }
  paused = !paused;
  if (paused) { clearTimeout(timer); loader?.pause(true); }
  else if (loader) { loader.pause(false); timer = setTimeout(finishStep, STEP_MS); }
  else schedule();
  updateButtons();
};

$('#stop').onclick = () => {
  stopped = true;
  paused = false;
  halt();
  if (current) { current.state = 'waiting'; current = null; renderTasks(); }
  say('system', 'Run stopped. Add a task or send a message to continue.');
  updateButtons();
};

// Removes the newest changed task's files and puts that task back in the queue.
$('#undo').onclick = () => {
  const last = files[files.length - 1];
  if (!last) return;
  halt();
  stopped = true;
  paused = false;
  if (current) current.state = 'waiting';
  current = null;
  files = files.filter((f) => f.taskId !== last.taskId);
  const task = tasks.find((t) => t.id === last.taskId);
  if (task) task.state = 'waiting';
  say('system', `Undid “${task ? task.title : last.name}”. The run is stopped.`);
  renderTasks();
  renderFiles();
  updateButtons();
};

updateButtons();
setTimeout(() => document.documentElement.classList.remove('anim'), 2600);
