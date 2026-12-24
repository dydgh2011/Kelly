// node --import: the planner's own code runs unchanged; only calls to Google go to the fake calendar instead.
const FAKE = process.env.KT_FAKE;
const real = globalThis.fetch;
globalThis.fetch = (input, init) => {
  const url = new URL(typeof input === 'string' ? input : input.url ?? input);
  if (/(^|\.)googleapis\.com$|^accounts\.google\.com$/.test(url.hostname)) return real(`${FAKE}${url.pathname}${url.search}`, init);
  return real(input, init);
};
