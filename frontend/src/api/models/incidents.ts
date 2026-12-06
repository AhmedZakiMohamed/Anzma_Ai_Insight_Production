export interface IncidentsList {
    incidents: Incident[];
}

export interface Incident {
    id:            number;
    title:         string;
    severity:      Severity;
    status:        Status;
    first_ts:      Date;
    last_ts:       Date;
    grouping_rule: GroupingRule;
    location_id:   number;
    zone:          string;
    building:      Building;
    alert_ids:     number[];
    rank:          number;
}

export type Building = "Main Tower" | "Data Center Annex";

export type GroupingRule = "same_asset_or_system_within_15_min";

export type Severity = "critical" | "warning";

export type Status = "open" | "resolved";
