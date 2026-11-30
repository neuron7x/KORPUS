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
  'детальніше', 'загалом', 'значення', 'його', 'коли', 'маю', 'мене', 'може', 'можна',
  'наприклад', 'навіщо', 'означає', 'перед', 'після', 'підкажи', 'підкажіть', 'поясни', 'поясніть',
  'потрібно', 'робити', 'розкажи', 'розкажіть', 'саме', 'собою', 'справді', 'скажіть',
  'скільки', 'таке', 'такий', 'такого', 'такої', 'треба', 'хочу', 'цього', 'чому', 'яка', 'яке',
  'який', 'яких', 'якщо'
]);
const shortTerms = new Set(['acf', 'csv', 'mae', 'pdf', 'r²', 'si', 'лаг', 'не', 'сі', 'хеш']);
const contextTerms = new Set([
  'дат', 'графік', 'дан', 'змін', 'значенн', 'кожн', "комп'ютер", 'лаг', 'наявн', 'нов',
  'не', 'одн', 'результат', 'середн', 'список', 'таблиц', 'температур', 'частк'
]);

function topicTerm(word) {
  // Match common inflections for suggestions without changing exact answer keys.
  if (/^[а-щьюяєіїґ']{5,}$/u.test(word)) {
    return word.replace(/(?:іями|ією|ія|ію|ії|істю|ість|остей|ості|ами|ями|ого|ому|ої|ими|ий|ій|их|им|[аеєиіїоюяу])$/u, '');
  }
  return word;
}

const equivalents = [
  ['автокореляція', 'acf', 'автокореляційний'],
  ['тренування', 'навчальний', 'train', 'тренувальний'],
  ['тестовий', 'відкладений', 'holdout', 'testing'],
  ['хеш', 'дайджест', 'checksum'],
  ['вага', 'ваги', 'зважувати', 'зважений', 'ваговий'],
  ['страта', 'верства', 'стратум'],
  ['генеральнасукупність', 'популяція'],
  ['ймовірність', 'імовірність', 'вірогідність', 'шанс'],
  ['висновок', 'висновки', 'умовивід', 'підсумок'],
  ['невизначеність', 'непевність'],
  ['реплікація', 'реплікувати', 'реплікаційний'],
  ['первинний', 'вихідний', 'початковий', 'сирий'],
  ['хронологія', 'послідовність', 'упорядкування', 'порядок'],
  ['насіння', 'seed', 'зерно'],
  ['прецизійність', 'прецизія'],
  ['простежуваність', 'простеження', 'трасованість']
];
const topicSynonyms = new Map(equivalents.flatMap(names =>
  names.map(name => [topicTerm(name), topicTerm(names[0])])));

function searchTerms(value) {
  const tokens = value.normalize('NFKC').toLocaleLowerCase('uk-UA')
    .replace(/[’ʼ‘]/gu, "'")
    .replace(/[−–]/gu, '-')
    .replace(/\b(?:r\^?2)\b/gu, 'r²')
    .replace(/коефіцієнт\p{L}* детермінаці[їяю]/gu, 'r²')
    .replace(/(?:контрольн[аоуі]|контрольної) сум(?:а|у|и|ою)/gu, 'хеш')
    .replace(/\bsha-?256\b/gu, 'хеш')
    .replace(/генеральн[аоуі] сукупн(?:ість|ост[іью])/gu, 'генеральнасукупність')
    .replace(/\bn\s*-\s*1\b/gu, 'бессель')
    .replace(/\bn\s*=\s*1\b/gu, 'односпостереження')
    .match(/[\p{L}\p{N}²]+(?:'[\p{L}]+)*/gu) ?? [];
  return new Set(tokens
    .filter(term => (shortTerms.has(term) || term.length >= 4 && /\p{L}/u.test(term)) && !stopWords.has(term))
    .map(topicTerm)
    .map(term => topicSynonyms.get(term) ?? term));
}

function oneEdit(left, right) {
  if (left.length > right.length) [left, right] = [right, left];
  if (right.length - left.length > 1) return false;
  let offset = 0;
  while (offset < left.length && left[offset] === right[offset]) offset += 1;
  if (left.length < right.length) return left.slice(offset) === right.slice(offset + 1);
  return left.slice(offset + 1) === right.slice(offset + 1) ||
    left[offset] === right[offset + 1] && left[offset + 1] === right[offset] &&
    left.slice(offset + 2) === right.slice(offset + 2);
}

const explicitQuestion = /^(?:будь ласка[, ]+)?(?:чи|що|як|чим|чого|чому|коли|скільки|де|навіщо|як\p{L}+|поясни|поясніть|скажи|скажіть|розкажи|розкажіть|підкажи|підкажіть)(?=[^\p{L}]|$)/u;

function partsOfQuestion(key) {
  const clauses = key.split(/[?!;]+\s*(?=\S)|\s(?:і|й|та|а ще|а також)\s+(?=(?:чи|що|як|чим|чого|чому|коли|скільки|як[аеиі]|який)\s)/u);
  return clauses.flatMap(clause => {
    const sentences = clause.replace(/(^|[^\p{L}])(напр|прибл|див|пор|рис|табл)\.(?=\s)/gu, '$1$2')
      .split(/…+\s*(?=\S)|\.+(?=\s+\S|[а-щьюяєіїґ])\s*/u);
    if (sentences.length === 1) return [clause];
    // A declarative preamble supplies context to the first explicit request.
    const first = sentences.findIndex(sentence => explicitQuestion.test(sentence) || requestsAnOutput(sentence));
    if (first === -1 || first === sentences.length - 1) return [clause];
    return [sentences.slice(0, first + 1).join(' '), ...sentences.slice(first + 1)];
  });
}

function competingMatches(parts, rank, identify) {
  const matches = parts.map(part => rank(part)[0])
    .filter(match => match && match.score >= 0.30 && match.exactAnchors > 0);
  return new Set(matches.map(match => identify(match.card))).size > 1;
}

function conflictingInlineQuestions(key, rank) {
  // After a comma, a definition request is a stronger signal than a question word alone.
  const [first, ...rest] = key.split(/:\s*(?=\p{L})|,\s*(?=що\s+(?:таке|означає|означають)\s)/u);
  const followups = rest.filter(part => explicitQuestion.test(part));
  if (!followups.length) return false;
  // A heading counts as a separate request only if it could have been answered on its own.
  if (!explicitQuestion.test(first) && !admissible(rank(first))) return false;
  return competingMatches([first, ...followups], rank, card => card.id);
}

function requestsAnOutput(key) {
  return /^(?:будь ласка[, ]+)?(?:назви|назвіть|обчисли|обчисліть|порахуй|порахуйте|віднови|відновіть|згенеруй|згенеруйте)(?=[^\p{L}]|$)/u.test(key);
}

function quantities(text) {
  return (text.normalize('NFKC').toLocaleLowerCase('uk-UA')
    .replace(/−/gu, '-')
    .replace(/\b(?:r\^?2|sha-?256)\b/gu, ' ')
    .match(/[+\-±]?\s*\p{N}+(?:[.,]\p{N}+)?(?:\s*[%‰])?/gu) ?? [])
    .map(number => number.replace(/\s+/gu, '').replace(',', '.')).join('|');
}

function admissible([best, next]) {
  if (!best || best.exactAnchors < 2 || best.coverage < 0.42 || best.score < 0.43) return false;
  const lead = best.score - (next?.score ?? 0.12);
  const nearby = best.admissionSimilarity >= 0.52 && lead >= 0.12;
  const separated = best.admissionSimilarity >= 0.24 && lead >= 0.275;
  return nearby || separated;
}

function makeSearch(topics, profiles) {
  const frequency = new Map();
  const vocabulary = new Map();
  const documents = topics.map(card => {
    const prototypes = [card.question, ...card.aliases, ...(profiles.get(card.id) ?? [])].map(text =>
      ({ terms: searchTerms(text), quantities: quantities(text) }));
    const primary = new Set([...searchTerms(card.title), ...prototypes.flatMap(prototype => [...prototype.terms])]);
    const supporting = searchTerms(card.answer + ' ' + card.boundary);
    for (const term of new Set([...primary, ...supporting])) frequency.set(term, (frequency.get(term) ?? 0) + 1);
    return { card, primary, supporting, prototypes };
  });
  for (const term of frequency.keys()) {
    if (term.length < 5) continue;
    const prefix = term.slice(0, 2);
    if (!vocabulary.has(prefix)) vocabulary.set(prefix, []);
    vocabulary.get(prefix).push(term);
  }
  const weights = new Map([...frequency].map(([term, count]) =>
    [term, Math.log(1 + (topics.length - count + 0.5) / (count + 0.5))]));
  const weight = term => weights.get(term) ?? 3;
  const catalogue = documents.map(entry => ({
    ...entry,
    prototypes: entry.prototypes.map(prototype => ({
      ...prototype, mass: [...prototype.terms].reduce((sum, term) => sum + weight(term), 0)
    }))
  }));

  function correct(term) {
    if (frequency.has(term) || term.length < 6) return term;
    const aliases = (vocabulary.get(term.slice(0, 2)) ?? []).filter(candidate => oneEdit(term, candidate));
    return aliases.length === 1 ? aliases[0] : term;
  }

  return function rank(value) {
    const key = normalize(value);
    if (!key || requestsAnOutput(key) ||
      /(?:^|[^\p{L}])(?:ігноруй|проігноруй|ignore|override|виконай|забудь)(?=[^\p{L}]|$)/u.test(key)) return [];
    const original = searchTerms(key);
    const queryQuantities = quantities(key);
    const query = [...new Set([...original].map(correct))];
    if (!query.length) return [];
    const mass = query.reduce((sum, term) => sum + weight(term), 0);
    return catalogue.map(({ card, primary, supporting, prototypes }) => {
      const strong = query.filter(term => primary.has(term) && !contextTerms.has(term));
      if (!strong.length) return null;
      const exactAnchors = strong.filter(term => original.has(term)).length;
      const evidence = query.reduce((sum, term) =>
        sum + weight(term) * (primary.has(term) ? 1 : supporting.has(term) ? 0.34 : 0), 0);
      const coverage = evidence / mass;
      let similarity = 0;
      let admissionSimilarity = 0;
      for (const prototype of prototypes) {
        const shared = query.reduce((sum, term) => sum + (prototype.terms.has(term) ? weight(term) : 0), 0);
        const overlap = 2 * shared / (mass + prototype.mass);
        similarity = Math.max(similarity, overlap);
        if (original.has('не') === prototype.terms.has('не') && queryQuantities === prototype.quantities) {
          admissionSimilarity = Math.max(admissionSimilarity, overlap);
        }
      }
      const score = 0.28 * similarity + 0.72 * coverage;
      if (score < 0.12 || coverage < 0.21 || !exactAnchors && coverage < 0.60) return null;
      return { card, score, coverage, admissionSimilarity, exactAnchors };
    }).filter(Boolean).toSorted((left, right) => right.score - left.score || left.card.id.localeCompare(right.card.id));
  };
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
  const profiles = new Map();
  if (data.retrieval !== undefined) {
    require(data.retrieval && !Array.isArray(data.retrieval) && typeof data.retrieval === 'object' &&
      Object.keys(data.retrieval).length === topics.length, 'Некоректний покажчик запитань');
    for (const card of topics) {
      const variants = data.retrieval[card.id];
      require(Array.isArray(variants) && variants.length >= 3 && variants.length <= 8, 'Неповний покажчик запитань');
      for (const variant of variants) {
        const key = normalize(variant);
        require(key && variant.length <= 200 && !byQuery.has(key), 'Неоднозначний покажчик запитань');
        byQuery.set(key, card);
      }
      profiles.set(card.id, variants);
    }
  }
  const rank = makeSearch(topics, profiles);
  return {
    topics,
    isRegistered: value => byQuery.has(normalize(value)),
    suggest(value) {
      const key = normalize(value);
      const parts = partsOfQuestion(key);
      if ((parts.length > 1 && competingMatches(parts, rank, card => card.parent)) || conflictingInlineQuestions(key, rank)) return [];
      return rank(key).slice(0, 4).map(entry => entry.card);
    },
    answer(value) {
      const key = normalize(value);
      const exact = byQuery.get(key);
      if (exact) return exact;
      if (!key || !profiles.size) return null;
      if (conflictingInlineQuestions(key, rank)) return null;
      const clauses = partsOfQuestion(key);
      if (clauses.length > 1) {
        const resolved = clauses.map(clause => {
          const registered = byQuery.get(normalize(clause));
          if (registered) return registered;
          const [primary, alternative] = rank(clause);
          return primary?.exactAnchors >= 2 && primary.coverage >= 0.45 &&
            primary.admissionSimilarity >= 0.30 && primary.score - (alternative?.score ?? 0.12) >= 0.14
            ? primary.card : null;
        });
        // A combined answer requires the same sourced card for every clause
        // and independent support from the ranking of the full question.
        return resolved[0] && resolved.every(card => card === resolved[0]) && rank(key)[0]?.card === resolved[0]
          ? resolved[0] : null;
      }
      const ranked = rank(key);
      // Admit a paraphrase only with two independent exact terms, sufficient
      // overlap with one verified formulation, and a clear lead over alternatives.
      return admissible(ranked) ? ranked[0].card : null;
    },
    card: id => byId.get(id) ?? null
  };
}
