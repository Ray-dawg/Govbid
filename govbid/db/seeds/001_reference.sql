-- Reference data: NAICS codes and federal departments.
-- Idempotent (ON CONFLICT DO NOTHING). Contains NO company facts. Tables are created in
-- migration 010. Extend by adding rows; never put claims about the bidder here.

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

-- The bidding entity row. Everything about the company is UNVERIFIED until a human enters
-- verified facts through the knowledge base (Phase 6). Only the legal name is supplied by
-- the owner decision record; business number and the rest are intentionally NULL.
INSERT INTO company_profile (company_name, legal_name, verified, verification_source)
SELECT 'Ray''s G-contracting Service Corp', 'Ray''s G-contracting Service Corp', false,
       'owner decision (legal name only); all other fields unset'
WHERE NOT EXISTS (SELECT 1 FROM company_profile);
