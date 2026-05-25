'''
Re-exports CompanyAssistantService and get_company_assistant_service()
 so other code can import them with one line: from src.company_assistant import CompanyAssistantService
'''


from src.company_assistant.service import CompanyAssistantService, get_company_assistant_service

__all__ = ['CompanyAssistantService', 'get_company_assistant_service']
