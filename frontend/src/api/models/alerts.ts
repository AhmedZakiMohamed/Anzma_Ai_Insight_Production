export interface AlertsList {
    count:  number;
    limit:  number;
    offset: number;
    items:  Item[];
}

export interface Item {
    id:               number;
    rule_id:          string;
    detection_method: DetectionMethod;
    severity:         Severity;
    status:           Status;
    title:            string;
    summary:          string;
    first_ts:         Date;
    last_ts:          Date;
    detected_ts:      Date;
    incident_id:      number;
    asset_id:         number;
    asset_name:       string;
    zone:             Zone;
    system_type:      SystemType;
}

export type DetectionMethod = "THRESHOLD" | "ANOMALY";

export type Severity = "WARNING" | "CRITICAL";

export type Status = "RESOLVED" | "OPEN";

export type SystemType = "CCTV" | "FIRE_ALARM" | "HVAC" | "ACCESS" | "NETWORK";

export type Zone = "Control Room" | "Server Room" | "Cold Aisle A" | "Lobby" | "Roof Plant";
