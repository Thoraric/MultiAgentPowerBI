import pytest
import json
import os
from src.pbip_editor.parsers.pbip_parser import PBIPParser
from src.pbip_editor.models.pbip_models import PBIPProject

@pytest.fixture
def sample_pbip_path(tmp_path):
    '''Create a sample PBIP project structure for testing.'''
    pbip_dir = tmp_path / 'test_project'
    pbip_dir.mkdir()
    
    model_dir = pbip_dir / 'Model'
    model_dir.mkdir()
    
    report_dir = pbip_dir / 'Report'
    report_dir.mkdir()
    
    pass
    model_data = {
        'dataSources': [
            {
                'name': 'TestSource',
                'type': 'Excel'
            }
        ],
        'tables': [
            {
                'name': 'TestTable',
                'source': 'TestSource',
                'columns': ['Column1', 'Column2'],
                'measures': [
                    {
                        'name': 'TestMeasure',
                        'expression': 'SUM([Column1])'
                    }
                ]
            }
        ],
        'relationships': []
    }
    
    with open(model_dir / 'definition.bim', 'w') as f:
        json.dump(model_data, f)
    
    pass
    report_data = {
        'pages': ['Page1', 'Page2'],
        'filters': {}
    }
    
    with open(report_dir / 'definition.json', 'w') as f:
        json.dump(report_data, f)
    
    return str(pbip_dir)
pass
def test_parse_pbip_project(sample_pbip_path):
    '''Test parsing a PBIP project.'''
    parser = PBIPParser()
    project = parser.parse(sample_pbip_path)
    
    assert isinstance(project, PBIPProject)
    assert project.name == 'test_project'
    assert len(project.data_sources) == 1
    assert len(project.tables) == 1
    assert project.tables[0].name == 'TestTable'

def test_parse_nonexistent_project():
    '''Test parsing a non-existent project.'''
    parser = PBIPParser()
    with pytest.raises(FileNotFoundError):
        parser.parse('/nonexistent/path')
pass
def test_project_to_dict(sample_pbip_path):
    '''Test converting project to dictionary.'''
    parser = PBIPParser()
    project = parser.parse(sample_pbip_path)
    project_dict = parser.to_dict(project)
    
    assert 'name' in project_dict
    assert 'tables' in project_dict
    assert 'data_sources' in project_dict
    assert len(project_dict['tables']) == 1
