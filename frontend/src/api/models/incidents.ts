// GET /incidents. Keys and types from the real sample (p2_incidents) and the OpenAPI schema. Text and enum fields are plain
// strings on purpose: the sample only holds status open/resolved and one grouping rule, and the server can send others.
export interface IncidentsList {
    incidents: Incident[];
}

export interface Incident {
    id:            number;
    title:         string;
    severity:      string;
    status:        string;
    first_ts:      string;
    last_ts:       string;
    grouping_rule: string;
    location_id:   number;
    zone:          string;
    building:      string;
    /** OpenAPI: items may be null (an incident without alerts on the list route). */
    alert_ids:     (number | null)[];
    rank:          number;
}
