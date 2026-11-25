-- ============================================================================
-- GovBid AI — Company Profile & Reference Data Seed
-- B10: Company profile, NAICS reference, Federal department reference
-- ============================================================================

-- ---------------------------------------------------------------------------
-- 1. Company Profile — Myra AI Inc.
-- ---------------------------------------------------------------------------
INSERT INTO company_profile (
    company_name,
    legal_name,
    address,
    website,
    certifications,
    naics_codes,
    cage_code,
    duns_number,
    key_personnel,
    past_contracts,
    capabilities_statement
) VALUES (
    'Myra AI Inc.',
    'Myra AI Inc.',
    '{
        "street": "350 Albert Street, Suite 1200",
        "city": "Ottawa",
        "province": "Ontario",
        "postal_code": "K1R 1A4",
        "country": "Canada"
    }'::jsonb,
    'https://myra-ai.com',
    ARRAY['Indigenous Business', 'Small Business'],
    ARRAY['541512', '541511', '541519', '541690', '518210'],
    'MYRA1',
    '123456789',
    '[
        {
            "name": "Sarah Whiteduck",
            "title": "Chief Executive Officer",
            "clearance_level": "Secret",
            "years_experience": 18,
            "specializations": ["Strategic Planning", "Government Relations", "Indigenous Business Development", "IT Service Delivery"]
        },
        {
            "name": "David Chen",
            "title": "Chief Technology Officer",
            "clearance_level": "Top Secret",
            "years_experience": 15,
            "specializations": ["Cloud Architecture", "Cybersecurity", "AI/ML", "Enterprise Integration", "DevSecOps"]
        },
        {
            "name": "Marie-Claire Bouchard",
            "title": "Vice President, Delivery",
            "clearance_level": "Secret",
            "years_experience": 12,
            "specializations": ["Agile Program Management", "Digital Transformation", "Change Management", "Quality Assurance"]
        }
    ]'::jsonb,
    '[
        {
            "contract_id": "W8474-21-0042",
            "department": "Department of National Defence",
            "title": "Enterprise Data Analytics Platform Modernization",
            "value": 4250000,
            "period": "2021-04 to 2024-03",
            "description": "Designed, developed, and deployed a cloud-based data analytics platform on the Secret network, enabling real-time intelligence analysis across multiple data sources. Migrated 12 legacy reporting systems to a unified Power BI and Python-based analytics environment."
        },
        {
            "contract_id": "EN578-20-0156",
            "department": "Shared Services Canada",
            "title": "Cloud Migration and Infrastructure Optimization",
            "value": 3100000,
            "period": "2020-09 to 2023-08",
            "description": "Led the migration of 85 applications from on-premises data centres to the Government of Canada Azure cloud environment. Implemented Infrastructure-as-Code using Terraform, established CI/CD pipelines, and achieved a 35% reduction in operational costs."
        },
        {
            "contract_id": "CW2237940",
            "department": "Employment and Social Development Canada",
            "title": "AI-Powered Document Processing System",
            "value": 1850000,
            "period": "2022-01 to 2023-12",
            "description": "Developed and deployed an AI/ML-based document classification and extraction system for processing citizen applications. Reduced manual processing time by 60% and improved accuracy to 97.3%. System processes over 50,000 documents monthly."
        }
    ]'::jsonb,
    'Myra AI Inc. is a certified Indigenous-owned IT consulting firm headquartered in Ottawa, Ontario, specializing in delivering innovative technology solutions to the Government of Canada. With over a decade of experience supporting federal departments including DND, SSC, ESDC, and CRA, we bring deep expertise in cloud architecture, cybersecurity, artificial intelligence, and data analytics. Our team of 75+ cleared professionals holds certifications across AWS, Azure, GCP, ITIL, PMP, CISSP, and CCSP, enabling us to deliver secure, scalable solutions that meet the most stringent government requirements including ITSG-33, PBMM, and CCCS guidelines.

Our core capabilities span the full technology lifecycle — from strategic advisory and architecture design through agile development, deployment, and managed services. We have a proven track record of delivering complex digital transformation initiatives on time and within budget, with particular strength in modernizing legacy systems, implementing cloud-native solutions on GC-approved platforms, and building AI/ML capabilities that drive operational efficiency. As an Indigenous Business certified under the Procurement Strategy for Indigenous Business (PSIB), Myra AI Inc. is committed to creating economic opportunities for Indigenous communities while delivering exceptional value to the Crown.'
)
ON CONFLICT DO NOTHING;


-- ---------------------------------------------------------------------------
-- 2. NAICS Reference Data
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS naics_reference (
    code        TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    category    TEXT NOT NULL
);

INSERT INTO naics_reference (code, description, category) VALUES
    -- Computer Systems & Software
    ('541511', 'Custom Computer Programming Services', 'Information Technology'),
    ('541512', 'Computer Systems Design Services', 'Information Technology'),
    ('541513', 'Computer Facilities Management Services', 'Information Technology'),
    ('541519', 'Other Computer Related Services', 'Information Technology'),
    ('511210', 'Software Publishers', 'Information Technology'),
    ('518210', 'Data Processing, Hosting, and Related Services', 'Information Technology'),
    ('519130', 'Internet Publishing and Broadcasting and Web Search Portals', 'Information Technology'),
    ('519190', 'All Other Information Services', 'Information Technology'),
    -- Telecommunications
    ('517110', 'Wired Telecommunications Carriers', 'Telecommunications'),
    ('517210', 'Wireless Telecommunications Carriers (except Satellite)', 'Telecommunications'),
    ('517410', 'Satellite Telecommunications', 'Telecommunications'),
    ('517911', 'Telecommunications Resellers', 'Telecommunications'),
    -- Management & Technical Consulting
    ('541611', 'Administrative Management and General Management Consulting Services', 'Consulting'),
    ('541612', 'Human Resources Consulting Services', 'Consulting'),
    ('541613', 'Marketing Consulting Services', 'Consulting'),
    ('541614', 'Process, Physical Distribution, and Logistics Consulting Services', 'Consulting'),
    ('541618', 'Other Management Consulting Services', 'Consulting'),
    ('541620', 'Environmental Consulting Services', 'Consulting'),
    ('541690', 'Other Scientific and Technical Consulting Services', 'Consulting'),
    -- Engineering & Science
    ('541330', 'Engineering Services', 'Engineering & Science'),
    ('541380', 'Testing Laboratories', 'Engineering & Science'),
    ('541710', 'Research and Development in the Physical, Engineering, and Life Sciences', 'Engineering & Science'),
    ('541715', 'Research and Development in the Physical, Engineering, and Life Sciences (except Nanotechnology and Biotechnology)', 'Engineering & Science'),
    ('541720', 'Research and Development in the Social Sciences and Humanities', 'Engineering & Science'),
    -- Administrative & Support Services
    ('561110', 'Office Administrative Services', 'Administrative & Support'),
    ('561210', 'Facilities Support Services', 'Administrative & Support'),
    ('561320', 'Temporary Staffing Services', 'Administrative & Support'),
    ('561330', 'Professional Employer Organizations', 'Administrative & Support'),
    ('561499', 'All Other Business Support Services', 'Administrative & Support'),
    ('561611', 'Investigation Services', 'Administrative & Support'),
    ('561612', 'Security Guards and Patrol Services', 'Administrative & Support'),
    ('561621', 'Security Systems Services (except Locksmiths)', 'Administrative & Support'),
    -- Training & Education
    ('611420', 'Computer Training', 'Training & Education'),
    ('611430', 'Professional and Management Development Training', 'Training & Education'),
    ('611519', 'Other Technical and Trade Schools', 'Training & Education'),
    -- Translation & Interpretation
    ('541930', 'Translation and Interpretation Services', 'Professional Services'),
    -- Accounting & Audit
    ('541211', 'Offices of Certified Public Accountants', 'Professional Services'),
    ('541219', 'Other Accounting Services', 'Professional Services')
ON CONFLICT (code) DO NOTHING;


-- ---------------------------------------------------------------------------
-- 3. Federal Department Reference Data
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS department_reference (
    code        TEXT PRIMARY KEY,
    full_name   TEXT NOT NULL,
    abbreviation TEXT NOT NULL
);

INSERT INTO department_reference (code, full_name, abbreviation) VALUES
    ('DND',   'Department of National Defence', 'DND'),
    ('PSPC',  'Public Services and Procurement Canada', 'PSPC'),
    ('ESDC',  'Employment and Social Development Canada', 'ESDC'),
    ('CRA',   'Canada Revenue Agency', 'CRA'),
    ('SSC',   'Shared Services Canada', 'SSC'),
    ('IRCC',  'Immigration, Refugees and Citizenship Canada', 'IRCC'),
    ('TC',    'Transport Canada', 'TC'),
    ('HC',    'Health Canada', 'HC'),
    ('ISED',  'Innovation, Science and Economic Development Canada', 'ISED'),
    ('NRCAN', 'Natural Resources Canada', 'NRCan'),
    ('ECCC',  'Environment and Climate Change Canada', 'ECCC'),
    ('GAC',   'Global Affairs Canada', 'GAC'),
    ('TBS',   'Treasury Board of Canada Secretariat', 'TBS'),
    ('CSC',   'Correctional Service of Canada', 'CSC'),
    ('CBSA',  'Canada Border Services Agency', 'CBSA'),
    ('RCMP',  'Royal Canadian Mounted Police', 'RCMP'),
    ('STATCAN', 'Statistics Canada', 'StatCan'),
    ('PHAC',  'Public Health Agency of Canada', 'PHAC'),
    ('PCO',   'Privy Council Office', 'PCO'),
    ('FIN',   'Department of Finance Canada', 'FIN'),
    ('JUS',   'Department of Justice Canada', 'JUS'),
    ('PSC',   'Public Safety Canada', 'PSC'),
    ('VAC',   'Veterans Affairs Canada', 'VAC'),
    ('AAFC',  'Agriculture and Agri-Food Canada', 'AAFC'),
    ('DFO',   'Fisheries and Oceans Canada', 'DFO'),
    ('CFIA',  'Canadian Food Inspection Agency', 'CFIA'),
    ('ISC',   'Indigenous Services Canada', 'ISC'),
    ('CIRNAC','Crown-Indigenous Relations and Northern Affairs Canada', 'CIRNAC'),
    ('CSE',   'Communications Security Establishment', 'CSE'),
    ('CSIS',  'Canadian Security Intelligence Service', 'CSIS'),
    ('PCH',   'Canadian Heritage', 'PCH'),
    ('WAGE',  'Women and Gender Equality Canada', 'WAGE'),
    ('CANNOR','Canadian Northern Economic Development Agency', 'CanNor'),
    ('ACOA',  'Atlantic Canada Opportunities Agency', 'ACOA'),
    ('WD',    'Western Economic Diversification Canada', 'WD'),
    ('CRTC',  'Canadian Radio-television and Telecommunications Commission', 'CRTC'),
    ('NRC',   'National Research Council Canada', 'NRC'),
    ('CSA',   'Canadian Space Agency', 'CSA'),
    ('LAC',   'Library and Archives Canada', 'LAC'),
    ('OPC',   'Office of the Privacy Commissioner of Canada', 'OPC')
ON CONFLICT (code) DO NOTHING;
