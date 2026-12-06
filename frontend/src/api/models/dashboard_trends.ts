export interface DashboardTrends {
    window:           Window;
    bucket_minutes:   number;
    buckets:          Date[];
    events_by_system: EventsBySystem;
    hvac_avg_temp:    number[];
    bandwidth_avg:    number[];
    bandwidth_peak:   number[];
    bandwidth_unit:   string;
    access_granted:   null[];
    access_denied:    number[];
    top_assets:       TopAssets;
}

export interface EventsBySystem {
    HVAC:       number[];
    NETWORK:    number[];
    ACCESS:     number[];
    CCTV:       number[];
    FIRE_ALARM: number[];
}

export interface TopAssets {
    labels: string[];
    values: number[];
}

export interface Window {
    from:  Date;
    to:    Date;
    hours: number;
}
