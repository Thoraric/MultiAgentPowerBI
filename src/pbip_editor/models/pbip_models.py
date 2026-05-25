from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


@dataclass
class DataSource:
    '''Represents a data source in PBIP project.'''

    name: str
    type: str
    connection_string: Optional[str] = None
    query: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Measure:
    '''Represents a calculated measure in a table.'''

    name: str
    dax_expression: str
    description: Optional[str] = None
    format_string: Optional[str] = None
    hidden: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Table:
    '''Represents a table in the data model.'''

    name: str
    source: str
    columns: List[str] = field(default_factory=list)
    measures: List[Measure] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Relationship:
    '''Represents a relationship between tables.'''

    name: str
    from_table: str
    from_column: str
    to_table: str
    to_column: str
    cardinality: str = 'Many-to-One'
    is_active: bool = True


@dataclass
class Report:
    '''Represents a Power BI report.'''

    name: str
    pages: List[str] = field(default_factory=list)
    filters: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PBIPProject:
    '''Represents a complete Power BI PBIP project.'''

    name: str
    path: str
    version: str = '1.0'
    created_date: datetime = field(default_factory=datetime.now)
    modified_date: datetime = field(default_factory=datetime.now)
    data_sources: List[DataSource] = field(default_factory=list)
    tables: List[Table] = field(default_factory=list)
    relationships: List[Relationship] = field(default_factory=list)
    reports: List[Report] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def get_table(self, table_name: str) -> Optional[Table]:
        return next((table for table in self.tables if table.name == table_name), None)

    def get_data_source(self, ds_name: str) -> Optional[DataSource]:
        return next((source for source in self.data_sources if source.name == ds_name), None)

    def get_report(self, report_name: str) -> Optional[Report]:
        return next((report for report in self.reports if report.name == report_name), None)
