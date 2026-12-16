export interface DashboardOverview {
    window:        Window;
    systems:       System[];
    kpis:          Kpi[];
    incident_bars: IncidentBar[];
}

export interface IncidentBar {
    asset_id:    number;
    asset_name:  string;
    system_type: string;
    resolved:    number;
    warning:     number;
    critical:    number;
    info:        number;
}

export interface Kpi {
    key:        string;
    label:      string;
    value:      number | null;
    unit:       string | null;
    definition: string;
    sub:        null | string;
}

export interface System {
    type:     string;
    status:   string;
    assets:   number;
    ok:       number;
    warning:  number;
    critical: number;
    no_data:  number;
    unknown:  number;
}

export interface Window {
    from:      Date;
    to:        Date;
    hours:     number;
    as_of:     Date;
    reference: string;
}
