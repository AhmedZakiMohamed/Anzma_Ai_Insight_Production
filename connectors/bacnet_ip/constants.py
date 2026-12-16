"""BACnet identifiers used by this adapter. Only what the read-only adapter needs; values are ASHRAE 135 enumerations as recalled by
the author and are NOT yet checked against the standard's text or a real device (recorded as unverified in the Phase 5 status)."""
from __future__ import annotations

# object types
ANALOG_INPUT, ANALOG_OUTPUT, ANALOG_VALUE = 0, 1, 2
BINARY_INPUT, BINARY_OUTPUT, BINARY_VALUE = 3, 4, 5
DEVICE = 8
MULTI_STATE_INPUT, MULTI_STATE_OUTPUT, MULTI_STATE_VALUE = 13, 14, 19
OBJECT_TYPE_NAMES = {ANALOG_INPUT: "analog-input", ANALOG_OUTPUT: "analog-output", ANALOG_VALUE: "analog-value",
                     BINARY_INPUT: "binary-input", BINARY_OUTPUT: "binary-output", BINARY_VALUE: "binary-value",
                     DEVICE: "device", MULTI_STATE_INPUT: "multi-state-input", MULTI_STATE_OUTPUT: "multi-state-output",
                     MULTI_STATE_VALUE: "multi-state-value"}
OBJECT_TYPE_IDS = {v: k for k, v in OBJECT_TYPE_NAMES.items()}
# Object types whose present-value this adapter reads as telemetry. Outputs are not excluded because they are written (we never write)
# but because commanding state is not a measurement; they can still be DISCOVERED.
TELEMETRY_TYPES = frozenset({ANALOG_INPUT, ANALOG_VALUE, BINARY_INPUT, BINARY_VALUE, MULTI_STATE_INPUT, MULTI_STATE_VALUE})

# properties
DESCRIPTION, DST_STATUS, LOCAL_DATE, LOCAL_TIME = 28, 24, 56, 57
MODEL_NAME, OBJECT_IDENTIFIER, OBJECT_LIST, OBJECT_NAME, OBJECT_TYPE = 70, 75, 76, 77, 79
OUT_OF_SERVICE, PRESENT_VALUE, RELIABILITY, STATUS_FLAGS = 81, 85, 103, 111
SYSTEM_STATUS, UNITS, UTC_OFFSET, VENDOR_ID, VENDOR_NAME = 112, 117, 119, 120, 121
PROPERTY_NAMES = {28: "description", 24: "daylight-savings-status", 56: "local-date", 57: "local-time", 70: "model-name",
                  75: "object-identifier", 76: "object-list", 77: "object-name", 79: "object-type", 81: "out-of-service",
                  85: "present-value", 103: "reliability", 111: "status-flags", 112: "system-status", 117: "units",
                  119: "utc-offset", 120: "vendor-identifier", 121: "vendor-name"}
# The ONLY properties this adapter may ask for (the read allowlist; anything else is refused before it is encoded).
READABLE_PROPERTIES = frozenset(PROPERTY_NAMES)

# engineering units -> the engine's closed source-unit tokens (connectors.engine.units); None = a unit the engine cannot convert
UNIT_TOKENS = {62: "C", 63: "K", 64: "degF", 98: "%", 29: "%", 47: "W", 48: "kW"}
UNIT_NAMES = {3: "amperes", 5: "volts", 27: "hertz", 29: "percent-relative-humidity", 47: "watts", 48: "kilowatts",
              62: "degrees-celsius", 63: "degrees-kelvin", 64: "degrees-fahrenheit", 95: "no-units", 98: "percent"}

# reliability: 0 = no-fault-detected
RELIABILITY_NAMES = {0: "no_fault_detected", 1: "no_sensor", 2: "over_range", 3: "under_range", 4: "open_loop", 5: "shorted_loop",
                     6: "no_output", 7: "unreliable_other", 8: "process_error", 9: "multi_state_fault", 10: "configuration_error",
                     12: "communication_failure", 13: "member_fault", 14: "monitored_object_fault", 15: "tripped"}

# status-flags bit positions
FLAG_IN_ALARM, FLAG_FAULT, FLAG_OVERRIDDEN, FLAG_OUT_OF_SERVICE = 0, 1, 2, 3

# error classes / codes (subset) used to classify device errors
ERROR_CLASS_DEVICE, ERROR_CLASS_OBJECT, ERROR_CLASS_PROPERTY, ERROR_CLASS_SECURITY = 0, 1, 2, 5
ERROR_CODE_UNKNOWN_OBJECT, ERROR_CODE_UNKNOWN_PROPERTY, ERROR_CODE_READ_ACCESS_DENIED = 31, 32, 27
ABORT_SEGMENTATION_NOT_SUPPORTED = 4
