export const scope = 'neutral-methodology';
const groups = ['n01', 'n02', 'n03', 'n04', 'n05', 'n06', 'n07'];
const ids = groups.flatMap(group => [group, ...[1, 2, 3, 4].map(n => group + '-' + n)]);
const hosts = new Set([
  'www.stat.berkeley.edu', 'scikit-learn.org', 'www.bipm.org', 'nap.nationalacademies.org',
  'unstats.un.org', 'stat.gov.ua', 'www.stats.gov.cn', 'www.itl.nist.gov', 'itl.nist.gov',
  'cctech.org.ua', 'irrigate.whu.edu.cn', 'elartu.tntu.edu.ua', 'homepage.zjut.edu.cn', 'www.lamda.nju.edu.cn', 'www.w3.org', 'csrc.nist.gov', 'www.nationalacademies.org', 'docs.python.org'
]);
const categories = new Set(['statistics', 'metrology', 'methodology']);
const labels = new Set(['SIX_PREDICATES_TRUE', 'PROVISIONAL', 'SOURCE_NOTE']);

function require(condition, message) {
  if (!condition) throw new Error(message);
}

function text(value) {
  return typeof value === 'string' && value.trim().length > 0;
}

export function normalize(value) {
  if (typeof value !== 'string' || value.length > 240) return '';
  return value.normalize('NFC')
    .toLocaleLowerCase('uk-UA')
    .replace(/[’ʼ‘]/gu, "'")
    .replace(/[−–]/gu, '-')
    .replace(/\s+/gu, ' ')
    .trim()
    .replace(/[?!.…]+$/gu, '')
    .trimEnd();
}

function validCitation(citation) {
  if (!citation || ![citation.title, citation.locator, citation.url].every(text)) return false;
  try {
    const url = new URL(citation.url);
    return url.protocol === 'https:' && hosts.has(url.hostname) && !url.username && !url.password && !url.port;
  } catch {
    return false;
  }
}

export function prepareCorpus(data) {
  require(data?.version === 1 && data.scope === scope && Array.isArray(data.cards), 'Непідтримуваний корпус');
  require(data.cards.length === ids.length, 'Неповний корпус');
  const byId = new Map();
  const byQuery = new Map();
  for (const card of data.cards) {
    require(card && ids.includes(card.id) && !byId.has(card.id), 'Некоректний ідентифікатор');
    const parent = card.id.split('-')[0];
    require(card.parent === parent && (card.id !== parent) === (card.evidence === 'SOURCE_NOTE'),
      'Некоректний зв’язок з темою');
    require([card.question, card.title, card.answer, card.boundary].every(text) &&
      labels.has(card.evidence) && categories.has(card.category) && Array.isArray(card.aliases), 'Некоректна картка');
    require(Array.isArray(card.citations) && card.citations.length > 0 &&
      card.citations.every(validCitation), 'Неприпустимі першоджерела');
    byId.set(card.id, card);
    for (const alias of [card.question, ...card.aliases]) {
      const key = normalize(alias);
      require(key && !byQuery.has(key), 'Порожній або неоднозначний варіант запитання');
      byQuery.set(key, card);
    }
  }
  for (const card of byId.values()) {
    require(byId.get(card.parent)?.category === card.category, 'Некоректний розділ');
  }
  return {
    topics: ids.map(id => byId.get(id)),
    answer: value => byQuery.get(normalize(value)) ?? null,
    card: id => byId.get(id) ?? null
  };
}
