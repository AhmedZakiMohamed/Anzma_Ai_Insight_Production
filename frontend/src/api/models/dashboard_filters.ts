export interface DashboardFiltersResponse {
    systems:            { code: string; assets: number | null }[];
    buildings:          { building_id: number; building_code: string; name: string }[];
    data_start:         string | null;
    data_end_exclusive: string | null;
}
