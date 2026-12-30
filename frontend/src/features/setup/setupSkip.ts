/** "Skip for now" is remembered on this device only. */
const KEY = 'anzma_setup_skipped'
export const setupSkipped = () => localStorage.getItem(KEY) === '1'
export const skipSetup = () => localStorage.setItem(KEY, '1')
