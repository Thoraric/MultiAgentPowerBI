from typing import List, Tuple
from src.pbip_editor.models.pbip_models import PBIPProject, Relationship
from config.pbip_config import pbip_config

class PBIPValidator:
    '''Validator for PBIP project integrity and quality.'''
    
    def __init__(self, project: PBIPProject):
        self.project = project
        self.errors: List[str] = []
        self.warnings: List[str] = []
    
    def validate(self) -> bool:
        '''Run all validations on the project.'''
        self.errors.clear()
        self.warnings.clear()
        
        self._validate_tables()
        self._validate_relationships()
        self._validate_measures()
        self._validate_data_sources()
        
        return len(self.errors) == 0
    
    def _validate_tables(self) -> None:
        '''Validate table structure.'''
        if not self.project.tables:
            self.warnings.append('No tables found in project')
            return
        
        for table in self.project.tables:
            if not table.name:
                self.errors.append('Table with empty name found')
            
            if not table.source:
                self.warnings.append(f'Table {table.name} has no source')
            
            if not table.columns:
                self.warnings.append(f'Table {table.name} has no columns')
    
    def _validate_relationships(self) -> None:
        '''Validate relationships structure.'''
        for rel in self.project.relationships:
            # Check if referenced tables exist
            from_table = self.project.get_table(rel.from_table)
            to_table = self.project.get_table(rel.to_table)
            
            if not from_table:
                self.errors.append(
                    f'Relationship {rel.name}: from_table {rel.from_table} not found'
                )
            
            if not to_table:
                self.errors.append(
                    f'Relationship {rel.name}: to_table {rel.to_table} not found'
                )
            
            # Check if columns exist
            if from_table and rel.from_column not in from_table.columns:
                self.errors.append(
                    f'Relationship {rel.name}: column {rel.from_column} not found in {rel.from_table}'
                )
            
            if to_table and rel.to_column not in to_table.columns:
                self.errors.append(
                    f'Relationship {rel.name}: column {rel.to_column} not found in {rel.to_table}'
                )
            
            # Validate cardinality
            valid_cardinalities = ['Many-to-One', 'One-to-Many', 'One-to-One', 'Many-to-Many']
            if rel.cardinality not in valid_cardinalities:
                self.errors.append(
                    f'Relationship {rel.name}: invalid cardinality {rel.cardinality}'
                )
    
    def _validate_measures(self) -> None:
        '''Validate measure definitions.'''
        for table in self.project.tables:
            for measure in table.measures:
                if not measure.name:
                    self.errors.append(f'Measure with empty name in table {table.name}')
                
                if not measure.dax_expression:
                    self.errors.append(
                        f'Measure {measure.name} in {table.name} has empty expression'
                    )
                else:
                    pass
                    self._validate_dax_expression(measure.dax_expression, measure.name)
    
    def _validate_dax_expression(self, expression: str, measure_name: str) -> None:
        '''Validate DAX expression syntax.'''
        # Check for balanced parentheses
        if expression.count('(') != expression.count(')'):
            self.errors.append(
                f'Measure {measure_name}: unbalanced parentheses in expression'
            )
        
        # Check for balanced quotes
        if expression.count("'") % 2 != 0:
            self.errors.append(
                f'Measure {measure_name}: unbalanced quotes in expression'
            )
    
    def _validate_data_sources(self) -> None:
        '''Validate data source configuration.'''
        if not self.project.data_sources:
            self.warnings.append('No data sources found in project')
            return
        
        for ds in self.project.data_sources:
            if not ds.name:
                self.errors.append('Data source with empty name found')
            
            if not ds.type:
                self.warnings.append(f'Data source {ds.name} has no type')
    
    def get_report(self) -> dict:
        '''Get validation report.'''
        return {
            'is_valid': len(self.errors) == 0,
            'error_count': len(self.errors),
            'warning_count': len(self.warnings),
            'errors': self.errors,
            'warnings': self.warnings,
            'summary': {
                'tables': len(self.project.tables),
                'measures': sum(len(t.measures) for t in self.project.tables),
                'relationships': len(self.project.relationships),
                'data_sources': len(self.project.data_sources)
            }
        }
