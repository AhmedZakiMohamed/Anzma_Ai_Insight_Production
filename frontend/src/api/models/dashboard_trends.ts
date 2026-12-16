export interface DashboardTrends {
    window:           Window;
    bucket_minutes:   number;
    buckets:          Date[];
    events_by_system: EventsBySystem;
    hvac_avg_temp:    (number | null)[];
    bandwidth_avg:    (number | null)[];
    bandwidth_peak:   (number | null)[];
    bandwidth_unit:   string;
    access_granted:   (number | null)[] | null;
    access_denied:    number[] | null;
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
