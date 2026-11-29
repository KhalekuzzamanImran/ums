from apps.reports.services.bms import HANDLER_KEY as BMS
from apps.reports.services.bms import authorize_bms_report, bms_report_dataset
from apps.reports.services.indicator import HANDLER_KEY as INDICATOR
from apps.reports.services.indicator import authorize_indicator_report, indicator_report_dataset

INTERACTIVE_REPORTS = {
    BMS: (authorize_bms_report, bms_report_dataset),
    INDICATOR: (authorize_indicator_report, indicator_report_dataset),
}
