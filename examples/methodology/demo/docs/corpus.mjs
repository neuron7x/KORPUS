export const scope = 'neutral-methodology';
const groups = ['n01', 'n02', 'n03', 'n04', 'n05', 'n06', 'n07'];
const ids = groups.flatMap(group => [group, ...[1, 2, 3, 4, 5, 6, 7, 8].map(n => group + '-' + n)]);
const hosts = new Set([
  'www.stat.berkeley.edu', 'scikit-learn.org', 'www.bipm.org', 'nap.nationalacademies.org',
  'unstats.un.org', 'stat.gov.ua', 'www.stats.gov.cn', 'www.itl.nist.gov', 'itl.nist.gov',
  'cctech.org.ua', 'irrigate.whu.edu.cn', 'elartu.tntu.edu.ua', 'homepage.zjut.edu.cn', 'www.lamda.nju.edu.cn', 'www.w3.org', 'csrc.nist.gov', 'www.nationalacademies.org', 'docs.python.org', 'aapor.org', 'www.nist.gov', 'jcgm.bipm.org'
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

const stopWords = new Set([
  'буде', 'бути', 'взагалі', 'відрізняється', 'відрізняються', 'впливає', 'дати',
  'детальніше', 'загалом', 'значення', 'його', 'коли', 'може', 'можна', 'означає', 'один',
  'перед', 'після', 'поясни', 'поясніть', 'потрібно', 'робити', 'розкажи',
  'розкажіть', 'саме', 'таке', 'такий', 'такого', 'такої', 'треба', 'чому',
  'яка', 'яке', 'який', 'яких', 'якщо'
]);
const shortTerms = new Set(['acf', 'si', 'r²', 'лаг']);
const contextTerms = new Set(['дат', 'графік', 'кожн', 'лаг', 'одн', 'середн', 'таблиц']);
const topicSynonyms = new Map([
  ['acf', 'автокореляц'],
  ['навчальн', 'тренуванн'],
  ['train', 'тренуванн']
]);

function topicTerm(word) {
  // Match common inflections for suggestions without changing exact answer keys.
  if (/^[а-щьюяєіїґ']{5,}$/u.test(word)) {
    return word.replace(/(?:іями|ією|ія|ію|ії|істю|ість|остей|ості|ами|ями|ого|ому|ої|ими|ий|ій|их|им|[аеєиіїоюяу])$/u, '');
  }
  return word;
}

function words(value) {
  const tokens = normalize(value).match(/r\^2|[\p{L}\p{N}²]+(?:'[\p{L}]+)*/gu) ?? [];
  const terms = tokens.map(token => token === 'r2' || token === 'r^2' ? 'r²' : token);
  return new Set(terms
    .filter(term => (shortTerms.has(term) || term.length >= 4 && /\p{L}/u.test(term)) && !stopWords.has(term))
    .map(topicTerm)
    .map(term => topicSynonyms.get(term) ?? term));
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
  const topics = ids.map(id => byId.get(id));
  const documentFrequency = new Map();
  const catalogue = topics.map(card => {
    const terms = new Set([card.question, card.title, ...card.aliases].flatMap(value => [...words(value)]));
    for (const term of terms) documentFrequency.set(term, (documentFrequency.get(term) ?? 0) + 1);
    return { card, terms };
  });
  return {
    topics,
    suggest(value) {
      const query = [...words(value)];
      if (!query.length) return [];
      return catalogue.map(({ card, terms }) => {
        const matched = query.filter(term => terms.has(term));
        const score = matched.some(term => !contextTerms.has(term))
          ? matched.reduce((total, term) => total + 1 / documentFrequency.get(term), 0)
          : 0;
        return { card, score };
      }).filter(entry => entry.score > 0)
        .sort((a, b) => b.score - a.score || a.card.id.localeCompare(b.card.id))
        .slice(0, 4).map(entry => entry.card);
    },
    answer: value => byQuery.get(normalize(value)) ?? null,
    card: id => byId.get(id) ?? null
  };
}
