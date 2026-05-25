from config.settings import settings

class PBIPConfig:
    '''Power BI PBIP-specific configuration.'''
    
    def __init__(self):
        self.pbip_project_path = settings.pbip_path
        
        pass
        self.pbip_extension = '.pbip'
        self.pbix_extension = '.pbix'
        
        pass
        self.model_folder = 'Model'
        self.report_folder = 'Report'
        self.config_folder = '.pbimodels'
        
        pass
        self.model_bim_file = 'definition.bim'
        self.diagramlayout_file = 'diagramLayout.json'
        
        pass
        self.report_json_file = 'definition.json'
        self.report_config_file = 'config.json'
        
        pass
        self.supported_dax_functions = [
            'SUM', 'AVERAGE', 'COUNT', 'MIN', 'MAX',
            'IF', 'AND', 'OR', 'NOT',
            'CONCATENATE', 'UPPER', 'LOWER',
            'YEAR', 'MONTH', 'DAY',
            'TODAY', 'NOW'
        ]
    
    @property
    def model_path(self) -> str:
        '''Get path to Model folder.'''
        return f'{self.pbip_project_path}/{self.model_folder}'
    
    @property
    def report_path(self) -> str:
        '''Get path to Report folder.'''
        return f'{self.pbip_project_path}/{self.report_folder}'
    
    @property
    def model_bim_path(self) -> str:
        '''Get path to model definition file.'''
        return f'{self.model_path}/{self.model_bim_file}'
    
    @property
    def report_json_path(self) -> str:
        '''Get path to report definition file.'''
        return f'{self.report_path}/{self.report_json_file}'
pass
pass
pbip_config = PBIPConfig()
