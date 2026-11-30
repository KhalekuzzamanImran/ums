from apps.reports.services.bms import HANDLER_KEY as BMS
from apps.reports.services.bms import authorize_bms_report, bms_report_dataset
from apps.reports.services.emissions import HANDLER_KEY as EMISSIONS
from apps.reports.services.emissions import authorize_emission_report, emission_report_dataset
from apps.reports.services.equipment import EQUIPMENT_REPORTS
from apps.reports.services.indicator import HANDLER_KEY as INDICATOR
from apps.reports.services.indicator import authorize_indicator_report, indicator_report_dataset
from apps.reports.services.operations import (
    ALERT_HANDLER,
    EQUIPMENT_HISTORY_HANDLER,
    MAINTENANCE_HANDLER,
    alert_report_dataset,
    authorize_alert_report,
    authorize_equipment_history,
    authorize_work_order_report,
    equipment_history_dataset,
    work_order_report_dataset,
)
from apps.reports.services.utility import HANDLER_KEY as UTILITY
from apps.reports.services.utility import authorize_utility_report, utility_report_dataset

INTERACTIVE_REPORTS = {
    BMS: (authorize_bms_report, bms_report_dataset),
    INDICATOR: (authorize_indicator_report, indicator_report_dataset),
    UTILITY: (authorize_utility_report, utility_report_dataset),
    EMISSIONS: (authorize_emission_report, emission_report_dataset),
    ALERT_HANDLER: (authorize_alert_report, alert_report_dataset),
    MAINTENANCE_HANDLER: (authorize_work_order_report, work_order_report_dataset),
    EQUIPMENT_HISTORY_HANDLER: (authorize_equipment_history, equipment_history_dataset),
    **EQUIPMENT_REPORTS,
}
