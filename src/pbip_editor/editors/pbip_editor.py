from typing import Optional, List
from datetime import datetime
from src.pbip_editor.models.pbip_models import (
    PBIPProject, Table, Measure, Relationship, DataSource
)

class BaseEditor:
    '''Base editor class for PBIP components.'''
    
    def __init__(self, project: PBIPProject):
        self.project = project
        self.project.modified_date = datetime.now()
pass
class ReportEditor(BaseEditor):
    '''Editor for Power BI reports within a PBIP project.'''
    
    def add_measure(self, table_name: str, measure_name: str, dax_expression: str) -> None:
        '''Add a new measure to a table.'''
        table = self.project.get_table(table_name)
        if not table:
            raise ValueError(f'Table not found: {table_name}')
        
        pass
        if any(m.name == measure_name for m in table.measures):
            raise ValueError(f'Measure already exists: {measure_name}')
        
        measure = Measure(
            name=measure_name,
            dax_expression=dax_expression
        )
        table.measures.append(measure)
    
    def remove_measure(self, table_name: str, measure_name: str) -> None:
        '''Remove a measure from a table.'''
        table = self.project.get_table(table_name)
        if not table:
            raise ValueError(f'Table not found: {table_name}')
        
        table.measures = [m for m in table.measures if m.name != measure_name]
    
    def update_measure(self, table_name: str, measure_name: str, 
                      dax_expression: str) -> None:
        '''Update a measure expression.'''
        table = self.project.get_table(table_name)
        if not table:
            raise ValueError(f'Table not found: {table_name}')
        
        measure = next((m for m in table.measures if m.name == measure_name), None)
        if not measure:
            raise ValueError(f'Measure not found: {measure_name}')
        
        measure.dax_expression = dax_expression
pass
class DataSourceEditor(BaseEditor):
    '''Editor for data sources in a PBIP project.'''
    
    def add_data_source(self, name: str, ds_type: str, 
                        connection_string: Optional[str] = None) -> None:
        '''Add a new data source.'''
        if any(ds.name == name for ds in self.project.data_sources):
            raise ValueError(f'Data source already exists: {name}')
        
        ds = DataSource(
            name=name,
            type=ds_type,
            connection_string=connection_string
        )
        self.project.data_sources.append(ds)
    
    def remove_data_source(self, name: str) -> None:
        '''Remove a data source.'''
        self.project.data_sources = [
            ds for ds in self.project.data_sources if ds.name != name
        ]
    
    def update_connection_string(self, ds_name: str, 
                                connection_string: str) -> None:
        '''Update data source connection string.'''
        ds = self.project.get_data_source(ds_name)
        if not ds:
            raise ValueError(f'Data source not found: {ds_name}')
        
        ds.connection_string = connection_string
pass
class TableEditor(BaseEditor):
    '''Editor for tables in a PBIP project.'''
    
    def add_table(self, name: str, source: str) -> None:
        '''Add a new table.'''
        if any(t.name == name for t in self.project.tables):
            raise ValueError(f'Table already exists: {name}')
        
        table = Table(name=name, source=source)
        self.project.tables.append(table)
    
    def remove_table(self, name: str) -> None:
        '''Remove a table.'''
        self.project.tables = [t for t in self.project.tables if t.name != name]
        
        # Also remove relationships involving this table
        self.project.relationships = [
            r for r in self.project.relationships 
            if r.from_table != name and r.to_table != name
        ]
    
    def add_column(self, table_name: str, column_name: str) -> None:
        '''Add a column to a table.'''
        table = self.project.get_table(table_name)
        if not table:
            raise ValueError(f'Table not found: {table_name}')
        
        if column_name not in table.columns:
            table.columns.append(column_name)
pass
class RelationshipEditor(BaseEditor):
    '''Editor for relationships in a PBIP project.'''
    
    def add_relationship(self, name: str, from_table: str, from_column: str,
                        to_table: str, to_column: str) -> None:
        '''Add a new relationship.'''
        if any(r.name == name for r in self.project.relationships):
            raise ValueError(f'Relationship already exists: {name}')
        
        rel = Relationship(
            name=name,
            from_table=from_table,
            from_column=from_column,
            to_table=to_table,
            to_column=to_column
        )
        self.project.relationships.append(rel)
    
    def remove_relationship(self, name: str) -> None:
        '''Remove a relationship.'''
        self.project.relationships = [
            r for r in self.project.relationships if r.name != name
        ]
