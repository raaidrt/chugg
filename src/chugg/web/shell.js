/* First-drill shell: plays one pre-computed drill while Python boots, then hands it over.
   Python computed every board, legal move, and hint in shell.py; this file only compares
   strings and renders the same markup as views.trainer, so the handoff morph changes nothing.
   Anything it can't do yet (menus, the library, the next draw) waits for Python. */
import './host.js';

const KEY = 'chugg-first-drill';
let data = null;
try { data = JSON.parse(document.getElementById('chugg-shell')?.textContent || 'null'); } catch { data = null; }
const host = window.chuggHost;
let saved = null;
try {
  saved = JSON.parse(localStorage.getItem(KEY) || 'null');
  if (saved?.format !== data?.format) saved = null;
} catch { saved = null; }
// The next drill Python drew last visit; the home screen too, if this release drew it.
const item = saved ? saved.item : data?.item;
const home = saved?.release === data?.release ? saved.home : data?.home;

const PIECE_NAMES = {p: 'pawn', n: 'knight', b: 'bishop', r: 'rook', q: 'queen', k: 'king'};
const SQUARE = /^[a-h][1-8]$/;
const e = text => String(text).replace(/[&<>"']/g, char => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#x27;'})[char]);
const button = (content, action, css = '', {value = '', label = '', disabled = false, extra = ''} = {}) => {
  const attributes = ['type="button"', `class="${e(css)}"`, `data-action="${e(action)}"`, `data-value="${e(value)}"`];
  if (label) attributes.push(`aria-label="${e(label)}"`);
  if (disabled) attributes.push('disabled');
  if (extra) attributes.push(extra);
  return `<button ${attributes.join(' ')}>${content}</button>`;
};
// Python formats the float width as repr does: 0.0, 20.0, 33.33333333333333.
const pyFloat = value => Number.isInteger(value) ? value.toFixed(1) : String(value);

let side = item?.side || (Math.random() < 0.5 ? 'w' : 'b');
const moves = item?.line.moves || [];
let drawn = null;
let drill = null;
// Every run of the drawn drill played to the end, so Python can save each one and schedule it.
const results = [];
let finished = null;
let queue = [];
let exploration = null;
let timer = null;
let due = 0;
let active = Boolean(data && item && host);

/* Booting Python blocks the main thread for a while once its files are local. `idle`
   resolves when that costs the least: the player has the board and it is their move (or the
   drill is over), or they have left Start untouched for a moment. */
let settle;
export const idle = new Promise(resolve => { settle = resolve; });
let waiting = setTimeout(() => settle(), 1500);
const settled = () => {
  if (drill && (drill.introducing || timer !== null)) return;
  if (!drill && !drawn) return;
  settle();
};

const fresh = introducing => ({ply: 0, selected: null, hints: 0, mistakes: 0, moveMistakes: 0, hint: false, message: 'Your move.', introducing});
const done = () => drill.ply >= moves.length;
const ownTurn = () => !drill.introducing && !done() && (drill.ply % 2 === 0 ? 'w' : 'b') === side;
const pieceAt = square => item.boards[drill.ply][(8 - Number(square[1])) * 8 + square.charCodeAt(0) - 97];
const own = piece => piece !== '.' && (piece === piece.toUpperCase()) === (side === 'w');
const destinations = () => drill.selected ? item.legal[drill.ply].filter(uci => uci.startsWith(drill.selected)).map(uci => uci.slice(2, 4)) : [];
const playerMoves = ply => moves.slice(0, ply).filter((_, index) => index % 2 === (side === 'w' ? 0 : 1)).length;

// Mirrors of Drill.attempt, select, move, show_hint, and reply in trainer.py.
function attempt(source, destination) {
  if (!ownTurn()) return;
  const uci = source + destination;
  const verdict = !item.legal[drill.ply].includes(uci) ? 'illegal' : uci === moves[drill.ply] ? 'correct' : 'different';
  drill.selected = null;
  if (verdict === 'correct') {
    Object.assign(drill, {ply: drill.ply + 1, moveMistakes: 0, hint: false, message: 'Correct.'});
    return;
  }
  drill.mistakes += 1;
  drill.moveMistakes += 1;
  if (drill.moveMistakes >= 2) {
    if (!drill.hint) { drill.hints += 1; drill.hint = true; }
    drill.message = `Wrong line: play ${item.san[drill.ply]}.`;
  } else {
    drill.message = verdict === 'illegal' ? 'Wrong line: that move is illegal.' : 'Wrong line. Try again.';
  }
}

function select(square) {
  if (!ownTurn() || !SQUARE.test(square)) return;
  if (drill.selected === square) drill.selected = null;
  else if (own(pieceAt(square))) drill.selected = square;
  else if (!drill.selected) drill.message = 'Pick one of your pieces first.';
  else attempt(drill.selected, square);
}

function move(source, destination) {
  if (!ownTurn() || source === destination || !SQUARE.test(source) || !SQUARE.test(destination)) return;
  if (!own(pieceAt(source))) return;
  drill.selected = source;
  if (own(pieceAt(destination))) { drill.selected = destination; return; }
  attempt(source, destination);
}

function hint() {
  if (ownTurn() && !drill.hint) {
    drill.hints += 1;
    drill.hint = true;
    drill.message = `Play ${item.san[drill.ply]}.`;
  }
}

// Mirrors of views.chessboard and views.trainer.
function chessboard() {
  const files = side === 'w' ? 'abcdefgh' : 'hgfedcba';
  const ranks = side === 'w' ? [8, 7, 6, 5, 4, 3, 2, 1] : [1, 2, 3, 4, 5, 6, 7, 8];
  const last = drill.ply ? moves[drill.ply - 1] : '';
  const hinted = drill.hint && !done() ? moves[drill.ply] : '';
  const interactive = ownTurn();
  const targets = destinations();
  const squares = [];
  ranks.forEach((rank, ri) => [...files].forEach((file, fi) => {
    const square = file + rank;
    const piece = pieceAt(square);
    const classes = ['square', (file.charCodeAt(0) - 97 + rank) % 2 === 0 ? 'dark' : 'light'];
    if (square === drill.selected) classes.push('selected');
    if (square === last.slice(0, 2) || square === last.slice(2, 4)) classes.push('last-move');
    if (square === hinted.slice(0, 2) || square === hinted.slice(2, 4)) classes.push('hinted');
    let content = '';
    let name = 'empty';
    if (piece !== '.') {
      const white = piece === piece.toUpperCase();
      content = data.pieces[(white ? 'w' : 'b') + piece.toUpperCase()];
      name = `${white ? 'White' : 'Black'} ${PIECE_NAMES[piece.toLowerCase()]}`;
    }
    if (targets.includes(square)) content += `<span class="destination${piece !== '.' ? ' capture' : ''}"></span>`;
    if (fi === 0) content += `<span class="rank-label" aria-hidden="true">${rank}</span>`;
    if (ri === 7) content += `<span class="file-label" aria-hidden="true">${file}</span>`;
    let markers = `data-testid="square-${square}" aria-pressed="${square === drill.selected}"`;
    if (interactive && own(piece)) markers += ' data-draggable="true"';
    squares.push(button(content, 'square', classes.join(' '), {value: square, label: `${square}, ${name}`, disabled: !interactive, extra: markers}));
  }));
  return `<div class="chessboard${interactive ? ' interactive' : ''}" role="group" aria-label="Chessboard, ${side === 'w' ? 'White' : 'Black'} at the bottom. Select a piece, then its destination.">${squares.join('')}</div>`;
}

function trainer() {
  const line = item.line;
  if (drill.introducing) {
    return `<main class="opening-intro" aria-live="polite"><h1 class="opening-intro-title">${e(line.name)}</h1></main>`;
  }
  const completed = playerMoves(drill.ply);
  const total = playerMoves(moves.length);
  const message = done() ? 'Line complete.' : ownTurn() ? drill.message : 'Chugg is moving…';
  const feedback = ['feedback', 'board-feedback'];
  if (drill.hint) feedback.push('is-hint');
  if (drill.moveMistakes) feedback.push('is-wrong');
  const wrap = ['board-wrap'];
  if (drill.moveMistakes) wrap.push(drill.mistakes % 2 ? 'wrong-flash-odd' : 'wrong-flash-even');
  const icons = data.icons;
  const actions = done()
    ? `<div class="completion-actions"><span class="completion-summary">Done · ${drill.mistakes} ${drill.mistakes === 1 ? 'retry' : 'retries'} · ${drill.hints} ${drill.hints === 1 ? 'hint' : 'hints'}</span>${button(icons.RotateCcw, 'replay', 'secondary-button', {label: 'Play again'})}${button('Next ' + icons.ArrowRight, 'start', 'primary-button next-opening-button')}</div>`
    : `<div class="drill-actions">${button(icons.Lightbulb + ' Hint', 'hint', 'secondary-button hint-button', {disabled: !ownTurn() || drill.hint})}</div>`;
  return `<main class="trainer-page" data-complete="${done()}">`
    + `<header class="training-heading">${button(icons.X, 'practice', 'icon-button trainer-exit', {label: 'Back to home'})}`
    + `<div class="training-heading-text"><h1 class="training-title" tabindex="-1">${e(line.name)}</h1>`
    + `<div class="training-meta"><span class="eco-tag">${e(line.eco)}</span><span>${side === 'w' ? 'White' : 'Black'}</span><span class="training-count">${completed}/${total}</span></div></div>`
    + `${button(icons.List, 'moves', 'icon-button trainer-moves', {label: 'View moves'})}</header>`
    + `<section class="training-board-section"><div class="board-stage"><div class="${feedback.join(' ')}" aria-live="polite"><p>${e(message)}</p></div>`
    + `<div class="${wrap.join(' ')}">${chessboard()}</div></div></section>`
    + `<section class="training-details" aria-label="Drill controls"><div class="progress-track" aria-hidden="true"><span style="width:${total ? pyFloat(completed / total * 100) : 0}%"></span></div>${actions}</section></main>`;
}

function render(focus = '') {
  if (drill && done() && finished !== drill) {
    finished = drill;
    results.push({mistakes: drill.mistakes, hints: drill.hints, completedAt: Date.now()});
  }
  host.render(drill ? `<div class="app-shell" data-training="true">${trainer()}<div class="update-notice"></div></div>` : home, focus);
  settled();
}

// Mirror of App.schedule and App.advance.
function schedule() {
  clearTimeout(timer);
  timer = null;
  if (!drill || done() || !(drill.introducing || !ownTurn())) return;
  const delay = drill.introducing ? 1000 : 650;
  due = performance.now() + delay;
  timer = setTimeout(() => {
    timer = null;
    const focus = drill.introducing ? '.training-title' : '';
    if (drill.introducing) drill.introducing = false;
    else if (!done() && !ownTurn()) { drill.ply += 1; drill.message = 'Your move.'; }
    schedule();
    render(focus);
  }, delay);
}

function dispatch(action, value) {
  if (!active) return;
  if (action === 'offline' || action === 'online') return;
  if (action === 'exploration') { exploration = value; return; }
  const before = drill?.ply;
  if (action === 'start' && !drill && !drawn) {
    drawn = {lineId: item.line.id, side, moves};
    drill = fresh(true);
    clearTimeout(waiting);
    window.scrollTo({top: 0});
  } else if (action === 'replay' && drill) {
    drill = fresh(false);
  } else if (action === 'practice' && drill) {
    drill = null;
    window.scrollTo({top: 0});
  } else if (action === 'square' && drill) select(value);
  else if (action === 'move' && drill) move(value.slice(0, 2), value.slice(2, 4));
  else if (action === 'hint' && drill) hint();
  else {
    // Python replays the latest request it can't answer yet, unless the player moved on.
    queue = [[action, value]];
    return;
  }
  queue = [];
  if (action === 'start' || action === 'replay' || action === 'practice' || drill?.ply !== before) schedule();
  render();
}

if (host) {
  host.claim = () => {
    if (!active) return 'null';
    active = false;
    clearTimeout(timer);
    const delay = timer === null ? null : Math.max(0, due - performance.now()) / 1000;
    return JSON.stringify({drawn, drill, results, exploration, queue, delay});
  };
  host.prepare = text => {
    try {
      localStorage.setItem(KEY, JSON.stringify({...JSON.parse(text), format: data?.format, release: data?.release}));
    } catch { /* Without storage the next visit simply starts from the build's first drill. */ }
  };
  if (!active) settle();
  if (active) {
    host.bind(dispatch);
    render();
  } else if (home) {
    // Nothing the shell can play (a line with a promotion): show the saved home, Start waiting.
    host.render(home, '');
    document.querySelector('#root .start-button')?.setAttribute('disabled', '');
  }
}
