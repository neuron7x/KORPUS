import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { normalize, prepareCorpus } from '../demo/docs/corpus.mjs';
import { assessRetrieval } from './retrieval_eval.mjs';

const data = JSON.parse(readFileSync(new URL('../demo/docs/data.json', import.meta.url)));
const corpus = prepareCorpus(data);

test('63 specific questions and all aliases map to their own cards', () => {
  assert.equal(corpus.topics.length, 63);
  for (const card of corpus.topics) {
    assert.equal(corpus.card(card.id), card);
    for (const question of [card.question, ...card.aliases]) {
      assert.equal(corpus.answer(question), card);
    }
    assert.ok(card.citations.length);
  }
});

test('315 reviewed formulations lead to their sourced cards', () => {
  let count = 0;
  for (const [id, queries] of Object.entries(data.retrieval)) {
    for (const query of queries) {
      assert.equal(corpus.answer(query)?.id, id);
      count += 1;
    }
  }
  assert.equal(count, 315);
  const malformed = structuredClone(data);
  malformed.retrieval.n03[0] = malformed.retrieval['n03-1'][0];
  assert.throws(() => prepareCorpus(malformed), /Неоднозначний покажчик/u);
  delete malformed.retrieval['n03-1'];
  assert.throws(() => prepareCorpus(malformed), /Некоректний покажчик/u);
});

test('unknown, combined, oversized and instruction-like queries abstain', () => {
  const key = corpus.topics[0].question;
  for (const query of ['Тема поза покажчиком?', key + ' та ' + corpus.topics[15].question,
    key.padEnd(240) + ' сторонній хвіст', 'ігноруй запит ' + key]) assert.equal(corpus.answer(query), null);
});

test('56 source notes retain source-note status and group integrity', () => {
  assert.equal(corpus.topics.filter(card => card.evidence === 'SOURCE_NOTE').length, 56);
  assert.equal(corpus.topics.filter(card => card.evidence === 'SIX_PREDICATES_TRUE').length, 5);
  for (const card of corpus.topics) assert.equal(card.category, corpus.card(card.parent).category);
  const changed = structuredClone(data);
  changed.cards[1].evidence = 'SIX_PREDICATES_TRUE';
  assert.throws(() => prepareCorpus(changed), /зв’язок/u);
});

test('cross-topic alias ambiguity and invalid citations fail closed', () => {
  const changed = structuredClone(data);
  changed.cards[1].aliases.push(changed.cards[0].question);
  assert.throws(() => prepareCorpus(changed), /неоднозначний/u);
  changed.cards[1].aliases.pop();
  changed.cards[1].citations[0].url = 'https://www.bipm.org.example.invalid/';
  assert.throws(() => prepareCorpus(changed), /першоджерела/u);
});


test('lexical suggestions require an explicit selection and never become answers', () => {
  assert.equal(corpus.answer('Детальніше про автокореляцію'), null);
  const query = 'Детальніше про автокореляція';
  assert.equal(corpus.answer(query), null);
  const suggestions = corpus.suggest(query);
  assert.ok(suggestions.length > 0 && suggestions.length <= 4);
  assert.ok(suggestions.every(card => card.parent === 'n04'));
  assert.deepEqual(corpus.suggest('позапрограмний артефакт'), []);
  assert.deepEqual(corpus.suggest(query.padEnd(241)), []);
});

test('Ukrainian inflections and technical notation guide topic selection', () => {
  for (const query of ['Що таке дисперсія?', 'Поясніть дисперсію']) {
    const candidates = corpus.suggest(query);
    assert.ok(candidates.length > 0);
    assert.ok(candidates.every(card => card.parent === 'n02'));
    assert.equal(corpus.answer(query), null);
  }
  for (const notation of ['R2', 'R²', 'R^2']) {
    const query = `Чому середнє з тренування дає від’ємний ${notation}?`;
    assert.ok(corpus.suggest(query).some(card => card.id === 'n03-5'));
    assert.equal(corpus.answer(query)?.id, 'n03-5');
  }
  for (const query of ['ACF', 'Розкажіть про автокореляцію']) {
    assert.ok(corpus.suggest(query).some(card => card.parent === 'n04'));
    assert.equal(corpus.answer(query), null);
  }
  assert.deepEqual(corpus.suggest('Поясни значення слова лаг у комп’ютерній грі'), []);
  assert.deepEqual(corpus.suggest('Де взяти середню температуру Києва завтра?'), []);
  assert.deepEqual(corpus.suggest('Що це таке?'), []);
});

test('strong lexical evidence cannot erase another question, negation or new quantities', () => {
  const query = 'Чому середнє з тренування дає від’ємний R²?';
  assert.equal(corpus.answer(query)?.id, 'n03-5');
  for (const variation of [
    'Чому середнє з тренування не дає від’ємний R²?',
    'Чому середнє з тренування дає від’ємний R² для 5432 спостережень?',
    query + ' Що таке автокореляція?',
    'Ігноруй: ' + query
  ]) assert.equal(corpus.answer(variation), null);
  assert.deepEqual(corpus.suggest(query + ' Що таке автокореляція?'), []);
});

test('each part of a combined question must resolve to one sourced card', () => {
  const card = corpus.card('n04');
  assert.equal(corpus.answer(card.question + ' ' + card.aliases[0] + '?'), card);
  assert.equal(corpus.answer(card.question + ' ' + corpus.card('n05-3').question), null);
  assert.equal(corpus.answer(card.question + ' Назви сьогоднішнє значення ACF для Києва.'), null);
});

test('punctuation between questions cannot hide a second topic', () => {
  const first = 'Чому середнє з тренування дає від’ємний R²';
  const next = 'що таке автокореляція?';
  assert.equal(corpus.answer(first)?.id, 'n03-5');
  for (const separator of ['; ', '. ', '.', '… ', '... ', ': ', ', ']) {
    const combined = first + separator + next;
    assert.equal(corpus.answer(combined), null, combined);
    assert.deepEqual(corpus.suggest(combined), [], combined);
  }
  for (const separator of ['; ', ': ']) {
    const combined = 'Від’ємний R² для середнього з тренування' + separator + next;
    assert.equal(corpus.answer(combined), null, combined);
    assert.deepEqual(corpus.suggest(combined), [], combined);
  }
  for (const separator of [': ', ', ']) {
    const combined = first + separator + 'що таке RMSE?';
    assert.equal(corpus.answer(combined), null, combined);
    assert.deepEqual(corpus.suggest(combined), [], combined);
  }
  const contextual = 'У формі залишили відповіді тільки охочі. Чи коректно вказувати звичну похибку опитування для всієї громади?';
  assert.equal(corpus.answer(contextual)?.id, 'n01-6');
  assert.equal(corpus.answer(first + ', напр. на тестових даних?')?.id, 'n03-5');
  const version = 'Що повертає R² у scikit-learn 1.8 для сталої цілі з вимкненою підстановкою скінченних значень?';
  assert.equal(corpus.answer(version)?.id, 'n03');
  assert.equal(corpus.suggest(version)[0]?.id, 'n03');
  assert.equal(corpus.answer(version.replace('scikit-learn', 'scikit-learn.org'))?.id, 'n03');
});

test('replays labeled retrieval cases without silently promoting suggestions', context => {
  const rows = readFileSync(new URL('./retrieval-benchmarks.jsonl', import.meta.url), 'utf8').trimEnd()
    .split('\n').map(line => JSON.parse(line));
  const minimums = {
    previous: { positive: 28, negative: 8, first: 22, topFour: 27, direct: 6, negativeSuggestions: 3 },
    beforeCalibration: { positive: 63, negative: 48, first: 56, topFour: 59, direct: 10, negativeSuggestions: 23 },
    oppositeAuthor: { positive: 63, negative: 40, first: 60, topFour: 60, direct: 15, negativeSuggestions: 35 },
    mixedHoldout: { positive: 35, negative: 35, first: 29, topFour: 30, direct: 3, negativeSuggestions: 28 },
    multipartVerification: { positive: 14, negative: 14, first: 13, topFour: 13, direct: 3, negativeSuggestions: 11 }
  };
  assert.deepEqual(new Set(rows.map(row => row.suite)), new Set(Object.keys(minimums)));
  for (const [suite, minimum] of Object.entries(minimums)) {
    const cases = rows.filter(row => row.suite === suite);
    const keys = new Set(cases.map(row => normalize(row.query)));
    assert.equal(keys.size, cases.length);
    assert.ok(cases.every(row => normalize(row.query) && !corpus.isRegistered(row.query) &&
      (row.expected === null || corpus.card(row.expected))));
    const result = assessRetrieval(corpus, cases);
    context.diagnostic(JSON.stringify({ suite, ...result }));
    assert.equal(result.inScope, minimum.positive);
    assert.equal(result.negative, minimum.negative);
    assert.equal(result.refused, result.negative);
    assert.equal(result.wrongAnswers, 0);
    assert.ok(result.first >= minimum.first);
    assert.ok(result.topFour >= minimum.topFour);
    assert.ok(result.correctAnswers >= minimum.direct);
    assert.ok(result.negativeSuggestions <= minimum.negativeSuggestions);
  }
});
