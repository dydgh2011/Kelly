import * as core from './core';
import * as learning from './learning';
import * as usage from './usage';
import * as knowledge from './knowledge';
import * as services from './services';
import * as kelly from './kelly';

export const en = {
  /** Locale for every number and date on screen. */
  locale: 'en-US',
  ...core,
  ...learning,
  ...usage,
  ...knowledge,
  ...services,
  ...kelly,
};

export type Dict = typeof en;
