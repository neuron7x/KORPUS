import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { prepareCorpus } from '../demo/docs/corpus.mjs';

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
    assert.equal(corpus.answer(query), null);
  }
  for (const query of ['ACF', 'Розкажіть про автокореляцію']) {
    assert.ok(corpus.suggest(query).some(card => card.parent === 'n04'));
    assert.equal(corpus.answer(query), null);
  }
  assert.deepEqual(corpus.suggest('Поясни значення слова лаг у комп’ютерній грі'), []);
  assert.deepEqual(corpus.suggest('Де взяти середню температуру Києва завтра?'), []);
  assert.deepEqual(corpus.suggest('Що це таке?'), []);
});
