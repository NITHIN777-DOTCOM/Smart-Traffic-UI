/**
 * Live (Pi) build: the mock and recorded-replay sources are swapped for this stub in
 * vite.config.ts, so no mock or recorded results are bundled into the live UI at all.
 */
export class MockDataSource {
  constructor() {
    throw new Error('The mock data source is not part of the live build')
  }
}
export class StaticDataSource {
  constructor() {
    throw new Error('The recorded replay source is not part of the live build')
  }
}
