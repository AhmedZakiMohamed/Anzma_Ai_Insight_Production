/** Where a dashboard lives: the default one is the Overview home, the others have their own address. */
export const dashboardPath = (id: number, defaultId: number | null) => (id === defaultId ? '/' : `/dashboards/${id}`)
