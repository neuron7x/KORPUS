import { normalize, prepareCorpus } from './corpus.mjs';

const get = id => document.getElementById(id);
const form = get('question-form');
const question = get('question');
const state = get('result-state');
const answer = get('answer');
const topics = get('topics');
const filter = get('topic-filter');
const topicSearch = get('topic-search');
const related = get('related');
const announcement = get('announcement');
const themeToggle = get('theme-toggle');
const presentToggle = get('present-toggle');
const stageControls = document.querySelector('.stage-controls');
const presentPrev = get('present-prev');
const presentNext = get('present-next');
let selected = null;
const route = [
  ['Відбір', 'n01'], ['Розкид', 'n02'], ['Похибка моделі', 'n03'],
  ['Часовий ряд', 'n04'], ['Одиниці', 'n05'], ['Повторення', 'n06'], ['Джерела', 'n07']
];
const initial = 'Оберіть приклад або введіть своє запитання.';
const noMatch = 'Не вдалося однозначно зіставити запит із перевіреною карткою.';
const noLink = 'За цим посиланням немає відповіді. Оберіть приклад зі списку.';
const evidenceLabels = {
  SIX_PREDICATES_TRUE: 'Шість предикатів виконано',
  PROVISIONAL: 'Попередня оцінка',
  SOURCE_NOTE: 'Відповідь за джерелом'
};
const publisherCopies = new Map([6, 7, 8, 10].map(chapter => [
  `https://www.nationalacademies.org/read/25303/chapter/${chapter}`,
  `https://uwnxt.nationalacademies.org/read/25303/chapter/${chapter}`
]));

const themeKey = 'korpus-methodology-theme';
const root = document.documentElement;

function applyTheme(theme) {
  root.dataset.theme = theme;
  themeToggle.setAttribute('aria-pressed', String(theme === 'camo'));
}

try {
  if (sessionStorage.getItem(themeKey) === 'light') applyTheme('light');
} catch (error) {
  if (error.name !== 'SecurityError') throw error;
}

themeToggle.addEventListener('click', () => {
  const theme = root.dataset.theme === 'camo' ? 'light' : 'camo';
  applyTheme(theme);
  try {
    sessionStorage.setItem(themeKey, theme);
  } catch (error) {
    if (error.name !== 'SecurityError' && error.name !== 'QuotaExceededError') throw error;
  }
});
themeToggle.disabled = false;

function sourceLink(label, url) {
  const link = document.createElement('a');
  link.href = url;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.title = 'Відкриється в новій вкладці';
  link.textContent = label;
  return link;
}

function show(card, missing, paraphrase = false) {
  selected = card;
  const position = route.findIndex(([, id]) => id === card?.parent);
  get('present-step').textContent = position < 0 ? 'Оберіть тему' : `${position + 1} / ${route.length}`;
  presentPrev.disabled = position < 1;
  presentNext.disabled = position >= route.length - 1;
  for (const button of get('demo-route').children) {
    if (button.dataset.route === card?.parent) button.setAttribute('aria-current', 'step');
    else button.removeAttribute('aria-current');
  }
  related.hidden = true;
  answer.hidden = !card;
  state.hidden = Boolean(card);
  for (const button of topics.querySelectorAll('button')) {
    if (button.dataset.card === card?.id) button.setAttribute('aria-current', 'true');
    else button.removeAttribute('aria-current');
  }
  if (!card) {
    state.textContent = missing;
    announcement.textContent = missing;
    return;
  }

  const evidenceLabel = evidenceLabels[card.evidence];
  get('evidence-state').textContent = paraphrase ? evidenceLabel + ' · Збіг за змістом' : evidenceLabel;
  answer.dataset.evidence = card.evidence;
  get('permalink').href = '#' + card.id;
  get('answer-title').textContent = card.title;
  get('answer-text').textContent = card.answer;
  get('answer-boundary').textContent = card.boundary;
  get('citations').replaceChildren(...card.citations.map(citation => {
    const item = document.createElement('li');
    item.append(sourceLink(citation.title, citation.url), ' · ' + citation.locator);
    const mirror = publisherCopies.get(citation.url);
    if (mirror) {
      const copy = sourceLink('Резервна сторінка видавця', mirror);
      copy.setAttribute('aria-label', 'Резервна сторінка видавця. ' + citation.title);
      item.append(' · ', copy);
    }
    return item;
  }));
  announcement.textContent = (paraphrase ? 'Картку підібрано за змістом. ' : 'Відповідь доступна. ') + card.title;
}

function updateUrl(card) {
  const url = new URL(location.href);
  url.search = '';
  url.hash = card?.id ?? '';
  if (url.href !== location.href) history.pushState(null, '', url);
}

function focusResult(target) {
  target.focus({ preventScroll: true });
  target.scrollIntoView({ block: 'nearest' });
}

function openCard(card, focusAnswer = false) {
  question.value = card.question;
  updateUrl(card);
  show(card);
  if (focusAnswer) focusResult(get('answer-title'));
}

form.addEventListener('submit', event => event.preventDefault());
document.querySelector('.skip-link').addEventListener('click', event => {
  event.preventDefault();
  (question.disabled ? state : question).focus();
});

try {
  announcement.textContent = state.textContent;
  const response = await fetch('./data.json', {
    credentials: 'omit',
    referrerPolicy: 'no-referrer',
    signal: AbortSignal.timeout(8_000)
  });
  if (!response.ok) throw new Error('Дані недоступні');
  const corpus = prepareCorpus(await response.json());

  for (const card of corpus.topics) {
    const item = document.createElement('li');
    const button = document.createElement('button');
    const label = document.createElement('span');
    const arrow = document.createElement('span');
    button.type = 'button';
    button.dataset.card = card.id;
    item.dataset.category = card.category;
    item.dataset.search = [card.title, card.question, ...card.aliases].map(normalize).join(' ');
    label.textContent = card.question;
    arrow.textContent = '↗';
    arrow.setAttribute('aria-hidden', 'true');
    button.append(label, arrow);
    button.addEventListener('click', () => openCard(card, true));
    item.append(button);
    topics.append(item);
  }

  for (const [label, id] of route) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.dataset.route = id;
    button.addEventListener('click', () => openCard(corpus.card(id), true));
    get('demo-route').append(button);
  }
  const updateTopics = () => {
    const query = normalize(topicSearch.value);
    const words = query ? query.split(' ') : [];
    let count = 0;
    for (const item of topics.children) {
      const categoryMatch = !filter.value || filter.value === item.dataset.category;
      const textMatch = words.every(word => item.dataset.search.includes(word));
      item.hidden = !categoryMatch || !textMatch || topicSearch.value.length > 240;
      if (!item.hidden) count += 1;
    }
    get('reset-filters').hidden = !filter.value && !topicSearch.value;
    get('topic-count').textContent = count ? `Питань у покажчику: ${count}` : 'За цим фільтром питань немає.';
  };
  get('reset-filters').addEventListener('click', () => {
    filter.value = '';
    topicSearch.value = '';
    updateTopics();
    topicSearch.focus();
  });
  filter.addEventListener('change', updateTopics);
  topicSearch.addEventListener('input', updateTopics);
  filter.disabled = false;
  topicSearch.disabled = false;
  updateTopics();

  form.addEventListener('submit', () => {
    const card = corpus.answer(question.value);
    updateUrl(card);
    show(card, noMatch, Boolean(card) && !corpus.isRegistered(question.value));
    if (card) {
      focusResult(get('answer-title'));
      return;
    }
    const alternatives = corpus.suggest(question.value);
    get('related-list').replaceChildren(...alternatives.map(candidate => {
      const item = document.createElement('li');
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = candidate.question;
      button.addEventListener('click', () => openCard(candidate, true));
      item.append(button);
      return item;
    }));
    related.hidden = !alternatives.length;
    focusResult(state);
  });

  const fromLink = () => {
    const card = corpus.card(location.hash.slice(1));
    question.value = card?.question ?? '';
    show(card, location.hash ? noLink : initial);
  };
  const stageMode = () => presentToggle.getAttribute('aria-pressed') === 'true';
  const setPresentation = enabled => {
    presentToggle.setAttribute('aria-pressed', String(enabled));
    presentToggle.textContent = enabled ? 'Вийти з показу' : 'Режим показу';
    document.body.classList.toggle('presentation', enabled);
    stageControls.hidden = !enabled;
    if (enabled && !selected) openCard(corpus.card(route[0][1]));
    window.scrollTo({ top: 0 });
  };
  const changeStage = direction => {
    const index = route.findIndex(([, id]) => id === selected?.parent);
    const next = route[index + direction];
    if (next) {
      openCard(corpus.card(next[1]));
      window.scrollTo({ top: 0 });
    }
  };
  presentToggle.addEventListener('click', () => setPresentation(!stageMode()));
  presentPrev.addEventListener('click', () => changeStage(-1));
  presentNext.addEventListener('click', () => changeStage(1));
  document.addEventListener('keydown', event => {
    if (!stageMode() || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (event.key === 'Escape') {
      setPresentation(false);
      presentToggle.focus();
    } else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault();
      changeStage(event.key === 'ArrowLeft' ? -1 : 1);
    }
  });
  presentToggle.disabled = false;
  window.addEventListener('hashchange', fromLink);
  window.addEventListener('popstate', fromLink);
  question.disabled = false;
  get('submit').disabled = false;
  fromLink();
} catch (error) {
  const failure = error?.name === 'TimeoutError'
    ? 'Не вдалося завантажити запитання вчасно.'
    : 'Демо тимчасово недоступне.';
  show(null, `${failure} Оновіть сторінку, щоб повторити завантаження.`);
}
