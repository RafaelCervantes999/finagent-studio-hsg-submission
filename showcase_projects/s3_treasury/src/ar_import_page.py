'''Streamlit page for importing the AR schedule CSV and showing the per-row report (REQ-002, REQ-016).'''

from __future__ import annotations

import tempfile

import streamlit as st

from src.ar_import_service import ArImportService
from src.import_report import ImportReport

#: The columns the AR schedule CSV must contain (REQ-002).
_CSV_COLUMNS: list[str] = ['customer', 'invoice id', 'currency', 'amount', 'expected receipt date']


class ArImportPage:
    '''Page where the user uploads the AR CSV and reads the per-row report (REQ-002, REQ-016).'''

    ar_import_service: ArImportService

    def __init__(self, ar_import_service: ArImportService) -> None:
        '''Create the page with its AR import service (REQ-002, REQ-016).'''
        self.ar_import_service = ar_import_service

    def import_csv(self, file_path: str) -> ImportReport:
        '''Returns the per-row report of the CSV file the user uploaded (REQ-002).'''
        return self.ar_import_service.import_csv(file_path)

    def render(self, report: ImportReport) -> None:
        '''Draws the per-row import report with imported and rejected rows and their reasons (REQ-002, REQ-016).'''
        st.markdown(
            '<div class="ct-title">AR schedule import</div>'
            '<div class="ct-sub">Import the accounts-receivable schedule from a CSV file and review every row. '
            'Imported invoices feed the collection scenarios of the 90-day forecast.</div>',
            unsafe_allow_html=True,
        )

        kept_message: tuple[str, str] | None = st.session_state.pop(
            'ar_import_message', None
        )
        if kept_message is not None:
            level, text = kept_message
            if level == 'success':
                st.success(text, icon=':material/check_circle:')
            else:
                st.error(text, icon=':material/error:')

        current_report: ImportReport = report
        if report.imported_count == 0 and not report.rejected_rows:
            current_report = st.session_state.get('ar_import_report', report)

        imported_count: int = current_report.imported_count
        rejected_count: int = len(current_report.rejected_rows)
        if imported_count == 0 and rejected_count == 0:
            status_card = ('', 'Last import', 'None yet', 'Upload a CSV file to start')
        elif rejected_count:
            status_card = ('ct-kpi-warn', 'Last import', 'Needs review', 'Some rows were rejected')
        else:
            status_card = ('ct-kpi-good', 'Last import', 'Complete', 'Every row was imported')
        cards = [
            ('ct-kpi-hero', 'Imported rows', str(imported_count), 'In the last import of this session'),
            ('ct-kpi-crit' if rejected_count else '', 'Rejected rows', str(rejected_count),
             'With the reason for each row' if rejected_count else 'No rejected rows'),
            status_card,
        ]
        for column, (tone, label, value, foot) in zip(st.columns(3), cards):
            column.markdown(
                f'<div class="ct-kpi {tone}"><div class="ct-kpi-label">{label}</div>'
                f'<div class="ct-kpi-value">{value}</div><div class="ct-kpi-foot">{foot}</div></div>',
                unsafe_allow_html=True,
            )
        st.write('')

        upload, guide = st.columns([3, 2], gap='medium')
        with guide:
            with st.container(key='ct_panel_ar_format'):
                chips = ''.join(f'<span class="ct-code">{column}</span>' for column in _CSV_COLUMNS)
                st.markdown(
                    '<div class="ct-section">File format</div>'
                    '<div class="ct-section-sub">A header row with these columns, then one invoice per row:</div>'
                    f'<div class="ct-cols">{chips}</div>'
                    '<div class="ct-kv"><span>Currency</span><span>CHF, EUR, USD or MXN</span></div>'
                    '<div class="ct-kv"><span>Amount</span><span>e.g. 12500.00</span></div>'
                    '<div class="ct-kv"><span>Expected receipt date</span><span>YYYY-MM-DD</span></div>',
                    unsafe_allow_html=True,
                )
                st.download_button(
                    'Download CSV template',
                    data=','.join(_CSV_COLUMNS) + '\n',
                    file_name='ar_schedule_template.csv',
                    mime='text/csv',
                    icon=':material/download:',
                    width='stretch',
                )
        with upload:
            with st.form('ar_import_form', clear_on_submit=True):
                st.markdown(
                    '<div class="ct-section">Upload the AR schedule</div>'
                    '<div class="ct-section-sub">Valid rows are imported; every other row is listed with its '
                    'reason.</div>',
                    unsafe_allow_html=True,
                )
                uploaded_file = st.file_uploader('AR schedule CSV file', type=['csv'])
                submitted: bool = st.form_submit_button(
                    'Import CSV', type='primary', icon=':material/upload:'
                )

        st.markdown(
            '<div class="ct-section">Import report</div>'
            '<div class="ct-section-sub">Rows that were not imported, with the reason.</div>',
            unsafe_allow_html=True,
        )
        if current_report.rejected_rows:
            rows: list[dict[str, int | str]] = [
                {'Row': rejected_row.row_number, 'Reason': rejected_row.reason}
                for rejected_row in current_report.rejected_rows
            ]
            st.dataframe(
                rows,
                hide_index=True,
                width='stretch',
                column_config={'Reason': st.column_config.TextColumn('Reason', width='large')},
            )
        elif imported_count > 0:
            st.markdown(
                '<div class="ct-alert ct-alert-good"><div class="ct-alert-icon">✓</div><div>'
                '<div class="ct-alert-title">All rows were imported successfully.</div>'
                '<div class="ct-alert-body">The invoices are now part of the 90-day forecast.</div></div></div>',
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                '<div class="ct-empty"><div class="ct-empty-icon">↑</div>'
                '<div class="ct-empty-title">No rows imported yet</div>'
                'Upload a CSV file to import the AR schedule.</div>',
                unsafe_allow_html=True,
            )

        if submitted:
            if uploaded_file is None:
                st.session_state['ar_import_message'] = (
                    'error',
                    'Please choose a CSV file to import.',
                )
                st.rerun()
            else:
                file_path: str = ''
                try:
                    with tempfile.NamedTemporaryFile(
                        mode='wb', suffix='.csv', delete=False
                    ) as temporary_file:
                        temporary_file.write(uploaded_file.getvalue())
                        file_path = temporary_file.name
                    new_report: ImportReport = self.import_csv(file_path)
                except RuntimeError as error:
                    message_text: str = str(error)
                    if file_path:
                        message_text = message_text.replace(
                            file_path, 'the uploaded file'
                        )
                    st.session_state['ar_import_message'] = ('error', message_text)
                    st.rerun()
                except Exception:
                    st.session_state['ar_import_message'] = (
                        'error',
                        'Could not import the CSV file. Please check the file and try again.',
                    )
                    st.rerun()
                else:
                    st.session_state['ar_import_report'] = new_report
                    st.session_state['ar_import_message'] = (
                        'success',
                        f'Imported {new_report.imported_count} rows; '
                        f'{len(new_report.rejected_rows)} rows were rejected.',
                    )
                    st.rerun()
