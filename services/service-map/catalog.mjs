// Hand-written part of the service map: what each service is for, and where it talks to the
// outside world. Everything else (networks, ports, volumes, links between services, live state)
// is read from Compose and Docker by collect.mjs, so it cannot drift from what actually runs.
//
// No URLs, keys or account names here: purposes only.

export const LAYERS = [
  { id: 'entry', label: 'Entry' },
  { id: 'gateway', label: 'Gateways' },
  { id: 'core', label: 'Core services' },
  { id: 'workers', label: 'Workers' },
];

export const SERVICES = {
  dashboard: {
    title: 'Dashboard',
    layer: 'entry',
    description: 'Admin screen. Behind a login and CSRF protection it reads the Controller, Learning and the LLM gateway, and records approval decisions.',
  },
  hermes: {
    title: 'Kelly (Hermes)',
    layer: 'entry',
    description: 'The assistant you talk to on Discord. It reaches other services only through the fixed operations of hermes-broker.',
    external: [{ name: 'Discord', purpose: 'Kelly chat bot' }],
  },
  'hermes-broker': {
    title: 'Hermes Broker',
    layer: 'gateway',
    description: 'The gate that lets through only the operations Kelly may use. It validates input, keeps an audit log and uses a separate key for each service.',
  },
  'llm-gateway': {
    title: 'LLM Gateway',
    layer: 'gateway',
    description: 'One place for every AI call. Free routes come first, paid ones only after approval; tokens and cost are recorded per call.',
    external: [{ name: 'AI providers', purpose: 'free and paid model calls' }],
  },
  'codex-login': {
    title: 'Codex Login',
    layer: 'gateway',
    description: "The bridge to Kelly's main model (the owner's ChatGPT subscription). The owner's Codex login lives only here, and only the LLM gateway calls it.",
    external: [{ name: 'OpenAI (ChatGPT)', purpose: 'Codex model calls and login refresh' }],
  },
  controller: {
    title: 'Task Controller',
    layer: 'core',
    description: 'Holds the coding task queue and states, the project registry, diff reviews and approval records.',
  },
  planner: {
    title: 'Planner',
    layer: 'core',
    description: 'Todos and schedule. Keeps in step with the dedicated Kelly calendar in Google Calendar and decides when briefings and reminders go out.',
    external: [{ name: 'Google Calendar', purpose: 'read and write the Kelly calendar' }],
  },
  knowledge: {
    title: 'Knowledge Store',
    layer: 'core',
    description: 'What is known about the owner (raw items, activities, pages and facts, profile). Conversations and attachments are kept as raw items.',
    external: [{ name: 'Ollama on the host', purpose: 'search embeddings (keyword search when it is off)' }],
  },
  'knowledge-media': {
    title: 'Attachment OCR & Transcription',
    layer: 'core',
    description: "Processes the knowledge store's images and lecture audio and video locally. Returns the results over a dedicated Unix socket.",
    external: [],
  },
  school: {
    title: 'School Connector',
    layer: 'core',
    description: 'Fetches news and material from Quercus, Piazza, UofT mail and course sites into the knowledge store.',
    external: [{ name: 'School sites & mail', purpose: 'read Quercus, Piazza, UofT mail and course sites' }],
  },
  learning: {
    title: 'Learning OS',
    layer: 'core',
    description: 'Learning domains, ideas, roadmap versions and prerequisites. AI drafts go through the LLM gateway.',
  },
  notifier: {
    title: 'Notifier',
    layer: 'core',
    description: 'Delivers notices from the other services to Discord.',
    external: [{ name: 'Discord', purpose: 'send notices' }],
  },
  'claude-worker': {
    title: 'Claude Worker',
    layer: 'workers',
    description: 'Takes coding tasks from the Controller and runs them with Claude Code. Has no Docker or GitHub access.',
    external: [{ name: 'Claude account', purpose: 'coding model calls' }],
  },
  'codex-worker': {
    title: 'Codex Worker',
    layer: 'workers',
    description: 'Takes coding tasks from the Controller and runs them with Codex. Has no Docker or GitHub access.',
    external: [{ name: 'OpenAI account', purpose: 'coding model calls' }],
  },
  'test-runner': {
    title: 'Test Runner',
    layer: 'workers',
    description: 'Runs the tests of finished tasks in isolation and reports the results to the Controller.',
  },
  'github-publisher': {
    title: 'GitHub Publisher',
    layer: 'workers',
    description: 'Publishes approved work to GitHub. Real publishing is currently switched off (dry-run mode).',
    external: [{ name: 'GitHub', purpose: 'publishing (off)' }],
  },
};
