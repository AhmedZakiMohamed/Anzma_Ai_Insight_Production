// DRAFT (not verified with the backend): ids of the per-installation switchable modules.
// TODO: align these ids with the backend once GET /auth/me really sends `enabledModules`. See docs/draft-shapes.md.
export const SWITCHABLE_MODULES = ['alerts', 'incidents', 'equipment', 'freshness', 'chat', 'analytics', 'connectors'] as const
export type ModuleId = (typeof SWITCHABLE_MODULES)[number]
