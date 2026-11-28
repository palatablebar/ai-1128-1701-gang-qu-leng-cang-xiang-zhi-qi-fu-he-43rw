import csv
import io

from ..berth_ledger.export import spreadsheet

VARIANCE_COLUMNS = (
    '单据', '修订', '片区', '分类', '影响权重', '结论', '结论依据', '账单小时', '账单金额',
    '点估计小时', '保守下沿', '保守上沿', '误差带小时', '核减小时', '核减金额',
    '证据等级', '证据依据', '回验可用', '缺失读数', '超域读数', '申诉截止余量小时',
    '申诉冻结', '海关签位', '补证优先级',
)


def export_variance_worksheet_csv(worksheet):
    sheet = io.StringIO(newline='')
    writer = csv.writer(sheet)
    writer.writerow(VARIANCE_COLUMNS)
    for line in worksheet['lines']:
        row = (
            line['key'], line['manifest_edition'], line['area'], line['cohort'], line['impact'],
            line['decision'], line['decision_reason'], line['billed_hours'], line['billed_amount'],
            line['point_estimate'], line['lower_hours'], line['upper_hours'], line['residual_band_hours'],
            line['reduction_hours'], line['reduction_amount'], line['evidence_grade'],
            ' | '.join(line['evidence_basis']), 'yes' if line['backcheck_usable'] else 'no',
            '/'.join(line['missing_inputs']), '/'.join(line['extrapolated_inputs']),
            line['claim_hours_remaining'], 'yes' if line['appeal_freeze'] else 'no',
            'yes' if line['customs_clearance'] else 'no',
            '' if line['supplement_priority'] is None else line['supplement_priority'],
        )
        writer.writerow(tuple(map(spreadsheet, row)))
    for item in worksheet.get('quarantined', []):
        writer.writerow(tuple(map(spreadsheet, (
            item['key'], item['manifest_edition'], '', '', '', '隔离-下一班', item['reason'], '', '', '', '', '', '',
            '', '', '', item['detail'], '', '', '', '', '', '', '',
        ))))
    return '﻿' + sheet.getvalue()
