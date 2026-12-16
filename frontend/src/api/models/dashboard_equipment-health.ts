export interface EquipmentHealth {
    window: Window;
    items:  Item[];
}

export interface Item {
    asset_id:         number;
    name:             string;
    system_type:      string;
    building:         Building;
    floor:            number;
    zone:             string;
    status:           Status;
    /** OpenAPI: string | null. */
    reason:           string | null;
    events:           number;
    faults:           number;
    warnings:         number;
    criticals:        number;
    active_criticals: number;
    /** OpenAPI: date-time | null (a never-seen asset). Wire is an ISO string. */
    last_seen:        string | null;
}

export type Building = "Main Tower" | "Data Center Annex";

export type Reason = "1 active critical condition(s)" | "4 active warning condition(s)" | "No warning or critical events";

export type Status = "CRITICAL" | "WARNING" | "OK";

export interface Window {
    from:  Date;
    to:    Date;
    hours: number;
}
