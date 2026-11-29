import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { prepareCorpus } from '../demo/docs/corpus.mjs';

const data = JSON.parse(readFileSync(new URL('../demo/docs/data.json', import.meta.url)));
const corpus = prepareCorpus(data);

test('35 specific questions and all aliases map to their own cards', () => {
  assert.equal(corpus.topics.length, 35);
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

test('28 source notes retain source-note status and group integrity', () => {
  assert.equal(corpus.topics.filter(card => card.evidence === 'SOURCE_NOTE').length, 28);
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
