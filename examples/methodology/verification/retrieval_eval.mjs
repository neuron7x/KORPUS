export function assessRetrieval(corpus, rows) {
  const result = {
    inScope: 0, refused: 0, negative: 0, negativeSuggestions: 0,
    first: 0, topFour: 0, correctAnswers: 0, wrongAnswers: 0
  };
  for (const { query, expected } of rows) {
    const direct = corpus.answer(query)?.id ?? null;
    const suggestions = corpus.suggest(query).map(card => card.id);
    if (direct !== null && direct !== expected) result.wrongAnswers += 1;
    if (expected === null) {
      result.negative += 1;
      if (direct === null) result.refused += 1;
      if (suggestions.length) result.negativeSuggestions += 1;
      continue;
    }
    result.inScope += 1;
    if (direct === expected) result.correctAnswers += 1;
    if (suggestions[0] === expected) result.first += 1;
    if (suggestions.includes(expected)) result.topFour += 1;
  }
  return result;
}
