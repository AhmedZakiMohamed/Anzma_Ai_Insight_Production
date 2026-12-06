// Query key factory. No ad-hoc key arrays elsewhere.
export const keys = {
  auth: {
    all: ['auth'] as const,
    me: ['auth', 'me'] as const,
  },
}
