-- ============================================================================
-- GovBid AI — Past Performance Narratives Seed
-- B19: 10 detailed case studies for past performance library
-- ============================================================================

CREATE TABLE IF NOT EXISTS past_performance (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_title   TEXT NOT NULL,
    client_department TEXT NOT NULL,
    contract_value  NUMERIC NOT NULL,
    period          TEXT NOT NULL,
    description     TEXT NOT NULL,
    outcomes        TEXT NOT NULL,
    relevance_tags  TEXT[] DEFAULT '{}',
    created_at      TIMESTAMPTZ DEFAULT now()
);

INSERT INTO past_performance (project_title, client_department, contract_value, period, description, outcomes, relevance_tags) VALUES

-- 1. SSC Cloud Migration
(
    'Enterprise Cloud Migration Program',
    'Shared Services Canada',
    4800000,
    '2022-04 to 2025-03',
    'Myra AI Inc. was engaged as the prime contractor to plan and execute the migration of 120 applications from three aging Government of Canada data centres to Microsoft Azure Canada Central and Canada East regions. The application portfolio included a mix of web applications (.NET and Java), database servers (SQL Server, Oracle, PostgreSQL), file servers, and legacy middleware platforms. The engagement spanned the full migration lifecycle from discovery and assessment through steady-state cloud operations.

During the Discovery phase, our team used Azure Migrate and custom Python-based dependency mapping scripts to inventory 340 virtual machines, 85 databases, and over 200 integration points. Each application was categorized using the 7Rs framework, resulting in 62 rehost candidates, 28 replatform candidates, 18 refactor candidates, and 12 retire/retain decisions. The Planning phase produced detailed cloud landing zone designs compliant with GC Cloud Guardrails, network architecture integrating with the SSC-managed WAN via ExpressRoute, and ITSG-33 PBMM security control mappings for the Azure environment.

Migration execution proceeded in 14 waves over 18 months, with each wave following a rigorous rehearse-migrate-validate-cutover cycle. Our team developed automated migration runbooks using Azure DevOps pipelines and Terraform, reducing per-application migration effort by 40% compared to manual approaches. A dedicated Migration Factory model with specialized teams for compute, database, and application migrations enabled parallel wave execution.',
    'All 120 applications were successfully migrated with zero data loss and a cumulative total of only 36 hours of planned downtime across all waves (against a target of 96 hours). Infrastructure operating costs were reduced by 38% ($1.2M annually) through right-sizing, reserved instances, and auto-scaling. Application availability improved from an average of 99.2% to 99.95%. Time to provision new infrastructure was reduced from 6-8 weeks to under 4 hours. The cloud environment achieved ITSG-33 Authority to Operate within 8 weeks of initial deployment. Three on-premises data centre rooms were decommissioned, recovering 4,200 square feet of facility space. The project was delivered 6 weeks ahead of schedule and $340,000 under budget. Client satisfaction was rated 4.7/5.0 in the final performance evaluation.',
    ARRAY['cloud migration', 'Azure', 'infrastructure', 'data centre', 'ITSG-33', 'IaC', 'Terraform', 'DevOps']
),

-- 2. DND Data Analytics Platform
(
    'Defence Intelligence Data Analytics Platform',
    'Department of National Defence',
    5200000,
    '2021-06 to 2024-05',
    'Myra AI Inc. designed, developed, and deployed a classified data analytics platform on the Department of National Defence Secret network, enabling intelligence analysts to perform advanced analytics across multiple structured and unstructured data sources. The platform replaced 14 legacy reporting systems — primarily Excel-based workflows and Access databases — with a unified, modern analytics environment.

The solution architecture comprised a data lakehouse built on Azure Synapse Analytics (deployed in the DND classified cloud enclave), with Apache Spark for large-scale data processing, Delta Lake for ACID-compliant data storage, and a semantic layer providing curated data products for analyst consumption. The visualization layer used Power BI Embedded with custom visuals developed specifically for intelligence analysis workflows, including geospatial mapping (using Mapbox GL JS with classified mapping data), network graph analysis, and temporal pattern analysis.

Our team of 12 (all holding Top Secret clearances) worked on-site within DND secure facilities using Agile methodology with two-week sprints. The project required close collaboration with intelligence analysts, data owners across multiple DND organizations, and the DND CIO branch for security architecture approval. A significant challenge was integrating data from sources with different classification levels and handling caveats, which required implementing a sophisticated data labelling and access control framework aligned with the DND Data Strategy and the Intelligence Data Management policy.',
    'The platform consolidated 14 legacy reporting systems into a single analytics environment, reducing analyst time spent on data preparation by 65% (from an average of 3.2 hours per analysis to 1.1 hours). Over 400 intelligence analysts across 6 DND organizations adopted the platform within the first year. The system processes an average of 2.3 million records daily across 28 data sources. Custom geospatial and network analysis visualizations reduced the time to produce standard intelligence products by 50%. The data quality framework identified and remediated 12,000 data quality issues in the first 6 months, improving confidence in analytical outputs. The platform achieved its Security Assessment and Authorization on the Secret network within the planned timeline. DND exercised both option years of the contract based on delivery performance, and the platform is now considered a core intelligence capability.',
    ARRAY['data analytics', 'business intelligence', 'Power BI', 'Azure Synapse', 'classified', 'defence', 'AI/ML', 'geospatial']
),

-- 3. CRA AI Document Processing
(
    'AI-Powered Tax Document Classification and Extraction',
    'Canada Revenue Agency',
    3100000,
    '2022-09 to 2024-08',
    'Myra AI Inc. developed and deployed an artificial intelligence system for the Canada Revenue Agency that automates the classification and data extraction of tax-related documents submitted by Canadian taxpayers. The system processes scanned paper documents and digital uploads including T4 slips, receipts, supporting letters, financial statements, and foreign tax documents across over 40 document types in both English and French.

The AI solution was built using a combination of computer vision (for document classification and layout analysis), optical character recognition (Tesseract and Azure Form Recognizer), and natural language processing (for entity extraction from unstructured text). The machine learning pipeline was implemented using Python, PyTorch, and Azure ML, with models trained on a curated dataset of 150,000 labelled documents provided by CRA (with appropriate privacy safeguards including data minimization and access controls). The system was designed to comply with the Directive on Automated Decision-Making, and an Algorithmic Impact Assessment determined an Impact Level II classification, requiring peer review of the AI system design and ongoing monitoring of decision quality.

A key challenge was achieving high accuracy across the diverse range of document formats, quality levels (including poor-quality scans, faxes, and photos taken with mobile phones), and languages. Our team implemented a confidence scoring mechanism that routes low-confidence classifications and extractions to human reviewers, ensuring that accuracy standards are maintained while maximizing automation benefits. The system architecture was designed for horizontal scaling to handle peak processing periods (February through April tax season).',
    'The system achieved a document classification accuracy of 97.3% and a data extraction accuracy of 94.8% across all document types, exceeding the 95% and 90% targets respectively. Processing throughput reached 52,000 documents per day during peak tax season, compared to a manual capacity of approximately 8,000 documents per day with the same staffing level. Manual processing effort was reduced by 60%, enabling CRA to reallocate 45 FTEs to higher-value review activities. Average document processing time was reduced from 12 minutes (manual) to 45 seconds (automated with human review for low-confidence items). The system maintained consistent performance across English and French documents (less than 1% accuracy differential). The Algorithmic Impact Assessment and peer review were completed successfully, and the system received authorization to operate in production. CRA estimated annual cost savings of $2.8M from the automation.',
    ARRAY['artificial intelligence', 'machine learning', 'document processing', 'OCR', 'NLP', 'computer vision', 'automation', 'tax']
),

-- 4. ESDC Benefits Portal
(
    'Citizen Benefits Portal Modernization',
    'Employment and Social Development Canada',
    2750000,
    '2023-01 to 2024-12',
    'Myra AI Inc. was engaged to design and develop a modern, accessible web portal enabling Canadian citizens to apply for, track, and manage their Employment Insurance (EI) and Canada Pension Plan (CPP) benefits online. The portal replaced a legacy J2EE application that was over 15 years old, suffered from poor performance, limited mobile compatibility, and significant accessibility barriers that disadvantaged Canadians with disabilities.

The new portal was developed using React (TypeScript) for the front-end, .NET 8 (C#) for the back-end API layer, and PostgreSQL for the application database, deployed on Azure App Service within the ESDC Azure tenant. The application integrates with multiple ESDC back-end systems including the EI mainframe system (via MuleSoft API gateway), the CPP/OAS calculation engine, the My Service Canada Account (MSCA) identity provider, GCNotify for email and SMS notifications, and Canada Post address validation services.

Accessibility was a primary design requirement, as the portal serves all Canadians including persons with disabilities. Our UX team conducted extensive user research including interviews and usability testing with persons with visual, motor, cognitive, and hearing disabilities. The application was designed to exceed WCAG 2.1 AA standards, with particular attention to screen reader compatibility, keyboard navigation, cognitive load reduction, and plain language content (Grade 6-8 reading level in both English and French). The development team used Agile methodology with 24 two-week sprints, with accessibility validation integrated into every sprint''s Definition of Done.',
    'The portal launched on schedule and within budget, serving over 3.2 million unique users in its first 12 months. Page load times improved from an average of 8.4 seconds (legacy portal) to 1.2 seconds, a 86% improvement. Mobile usage increased from 12% (legacy) to 58% of total sessions, reflecting the responsive design. Accessibility compliance was validated through independent third-party audit (achieving WCAG 2.1 AA with 98% conformance) and usability testing with persons with disabilities (satisfaction score of 4.4/5.0). Online application completion rates increased from 64% (legacy) to 89%, reducing abandoned applications by 25 percentage points. Call centre volume related to application status inquiries decreased by 34% due to improved self-service tracking features. The portal received a Government of Canada Digital Excellence Award for accessibility. User satisfaction (measured via on-page surveys) averaged 4.2/5.0, compared to 2.8/5.0 for the legacy portal.',
    ARRAY['web development', 'citizen services', 'accessibility', 'WCAG', 'React', '.NET', 'modernization', 'bilingual', 'UX']
),

-- 5. RCMP Cybersecurity Assessment
(
    'Enterprise Cybersecurity Posture Assessment',
    'Royal Canadian Mounted Police',
    1950000,
    '2023-06 to 2024-11',
    'Myra AI Inc. conducted a comprehensive cybersecurity assessment of the RCMP enterprise IT environment, covering both the unclassified (Protected B) and classified (Secret) network segments. The assessment encompassed 280 systems, 65 web applications, 12 network segments, and the cloud infrastructure hosted in the RCMP Azure tenant. All assessment activities were performed by team members holding Top Secret security clearances.

The assessment scope included vulnerability assessment and penetration testing of internal and external-facing infrastructure, web application security testing (following OWASP Testing Guide v4.2), wireless network security assessment, security architecture review against ITSG-33 PBMM and Secret profiles, review of security policies, procedures, and governance against Treasury Board Policy on Government Security and CCCS guidance, endpoint security configuration assessment against CIS Benchmarks and CCCS hardening guides, identity and access management review, security awareness maturity evaluation, and incident response capability assessment using the CCCS Cyber Resilience Assessment framework.

The engagement required careful coordination with the RCMP IT Security team to define rules of engagement, testing windows, and escalation procedures to avoid operational disruption. Penetration testing activities on production systems were conducted during approved maintenance windows with real-time communication channels to the RCMP Security Operations Centre. Our team used a combination of commercial tools (Tenable Nessus, Burp Suite Professional, CrowdStrike) and open-source tools (Nmap, Metasploit, BloodHound, Responder) to conduct thorough testing while maintaining operational safety.',
    'The assessment identified 847 findings across severity levels: 12 Critical, 43 High, 198 Medium, and 594 Low. Critical findings included two externally exploitable vulnerabilities in web applications that could have enabled unauthorized access to Protected B data, and a privilege escalation path in Active Directory that could have granted domain administrator access from a standard user account. A prioritized 30-60-90 day Remediation Roadmap was delivered, with the RCMP remediating all Critical findings within 15 days (ahead of the 30-day target) and all High findings within 45 days. After remediation, a validation assessment confirmed a 100% closure rate for Critical findings and 95% for High findings. The security architecture review resulted in 28 recommendations that were incorporated into the RCMP IT Security Modernization roadmap. The incident response assessment identified specific capability gaps that informed a $1.2M investment in enhanced security monitoring and incident response tools. Overall security posture maturity improved from Level 2 to Level 3 on the CCCS Cyber Resilience Assessment scale.',
    ARRAY['cybersecurity', 'penetration testing', 'vulnerability assessment', 'ITSG-33', 'security architecture', 'incident response', 'CCCS']
),

-- 6. IRCC Case Management System
(
    'Immigration Case Management System Enhancement',
    'Immigration, Refugees and Citizenship Canada',
    3400000,
    '2022-03 to 2024-09',
    'Myra AI Inc. was engaged to enhance and modernize the IRCC Global Case Management System (GCMS) integration layer, developing new API-based services to support the processing of immigration, refugee, and citizenship applications. The project focused on building microservices to replace legacy batch processing workflows, enabling real-time case status updates, automated eligibility screening, and integration with external systems including the CBSA Integrated Customs Enforcement System, the RCMP Canadian Police Information Centre, and international partner systems.

The technical solution was built using Java 17 with Spring Boot microservices, deployed on Red Hat OpenShift (Kubernetes) within the IRCC data centre environment. The microservices architecture implemented domain-driven design with bounded contexts for application intake, eligibility assessment, background checks, and decision management. An event-driven architecture using Apache Kafka enabled asynchronous processing and real-time event streaming between services. The API gateway (Kong) provided centralized authentication, rate limiting, and API lifecycle management.

The project presented unique challenges related to data sensitivity (immigration case data is highly sensitive and subject to the Privacy Act and the Immigration and Refugee Protection Act), system availability requirements (GCMS is a mission-critical system with 24/7 availability requirements), and the complexity of immigration business rules (over 400 eligibility rules across 60+ immigration program categories). Our team worked closely with IRCC immigration officers, policy analysts, and IT architects to ensure that the technical solution accurately implemented the complex business logic while maintaining system stability and performance.',
    'The new microservices layer processed an average of 45,000 transactions daily, compared to 12,000 under the legacy batch processing model, a 275% throughput improvement. Real-time case status updates replaced overnight batch refreshes, enabling immigration officers to see current case status within seconds rather than waiting up to 24 hours. Automated eligibility pre-screening reduced manual assessment time by 40% for straightforward applications, enabling officers to focus on complex cases. System availability exceeded 99.97% over the 30-month engagement period. API response times averaged 180ms (p95: 450ms), meeting the sub-500ms performance target. The event-driven architecture enabled the implementation of a real-time analytics dashboard used by IRCC senior management for operational decision-making. Integration with CBSA and RCMP systems was achieved through secure, standards-based APIs, replacing manual file-transfer processes and reducing background check turnaround from 5 days to under 24 hours for standard cases. The modernized platform was cited in the IRCC Departmental Results Report as a key enabler of improved processing times.',
    ARRAY['case management', 'microservices', 'Java', 'Kubernetes', 'API', 'Kafka', 'immigration', 'modernization']
),

-- 7. StatCan Data Platform
(
    'National Statistical Data Collection and Dissemination Platform',
    'Statistics Canada',
    2200000,
    '2023-04 to 2025-03',
    'Myra AI Inc. developed a modern data collection and dissemination platform for Statistics Canada, enabling the agency to collect survey data from Canadian households and businesses through digital channels and disseminate statistical products through an enhanced public-facing data portal. The platform replaced several aging survey collection tools and provided a unified framework for deploying new surveys rapidly.

The data collection component was built as a progressive web application (PWA) using Vue.js 3, enabling respondents to complete surveys on any device (desktop, tablet, smartphone) with offline capability for areas with limited internet connectivity. The survey engine supported complex skip logic, piping, validation rules, and multi-language content (English, French, and select Indigenous languages for specific surveys). The back-end survey management system, built on Python (FastAPI) with PostgreSQL, enabled StatCan survey methodologists to design and deploy new surveys without developer intervention through a visual survey builder interface.

The data dissemination component enhanced the public-facing StatCan data portal with improved search, visualization, and data download capabilities. An API layer (GraphQL) enabled programmatic access to statistical data products for researchers, journalists, and third-party application developers. Data visualization components (built with D3.js) provided interactive charts, maps, and tables that automatically adapt to the dataset being displayed.

Privacy and confidentiality were paramount considerations, as StatCan data is protected under the Statistics Act which carries severe penalties for unauthorized disclosure. The platform implemented differential privacy techniques for public-facing aggregate data, secure multi-party computation for sensitive data linkages, and rigorous access controls with full audit logging.',
    'The platform was adopted for 23 national surveys in its first year of operation, with an average deployment time of 3 weeks per survey compared to 8-12 weeks under the legacy approach. Digital survey response rates increased by 18 percentage points (from 52% to 70%) due to the improved respondent experience and mobile compatibility. Survey completion times decreased by 25% due to optimized navigation and adaptive question flow. The dissemination portal API received over 2.1 million requests in its first 6 months from 340 registered developers and organizations. Data visualization engagement (measured by time-on-page) increased by 145% compared to the legacy static tables. The platform maintained zero confidentiality breaches throughout the engagement, with successful completion of a Privacy Impact Assessment and Threat and Risk Assessment. Accessibility compliance was validated at WCAG 2.1 AA, and the platform received positive feedback from Statistics Canada''s Accessibility Advisory Committee.',
    ARRAY['data collection', 'survey', 'data visualization', 'Vue.js', 'Python', 'GraphQL', 'privacy', 'statistics', 'open data']
),

-- 8. HC Regulatory System
(
    'Health Product Regulatory Submission Management System',
    'Health Canada',
    2900000,
    '2021-11 to 2024-04',
    'Myra AI Inc. designed and developed a regulatory submission management system for Health Canada''s Health Products and Food Branch (HPFB), streamlining the intake, tracking, review, and approval workflow for pharmaceutical, medical device, and natural health product submissions. The system replaced a paper-heavy process supplemented by disconnected spreadsheets and shared drives, which resulted in lengthy processing times and limited visibility into submission status.

The solution was developed as a web application using Angular 15 for the front-end, .NET 7 (C#) for the back-end, and SQL Server for the database, deployed on the Health Canada Azure tenant. The system implemented a configurable workflow engine (built on the Windows Workflow Foundation successor, Elsa Workflows) that models the complex regulatory review process with parallel review tracks, mandatory hold points, escalation rules, and approval gates. Document management was integrated with the departmental SharePoint Online environment, with metadata-driven classification and retention policies aligned with Health Canada''s Information Management framework.

The system integrates with the Common Electronic Submission Gateway (CESG) for electronic submission intake, the Drug Product Database for published product information, and GCNotify for automated status notifications to submitters. A significant challenge was modelling the regulatory review workflow, which varies significantly across product types (pharmaceuticals, medical devices, natural health products) and submission types (new drug submission, supplemental submission, variation, notification) with over 200 distinct workflow configurations. Our team worked closely with regulatory reviewers and policy staff across four HPFB directorates to map and validate every workflow variant.',
    'The system reduced average submission processing time by 35% (from 180 days to 117 days for standard pharmaceutical submissions), contributing to Health Canada meeting its international performance benchmarks. Regulatory reviewers reported a 50% reduction in time spent on administrative tasks (tracking, routing, status inquiries) due to automated workflow management and self-service dashboards. Submission intake processing time decreased from 5 business days (manual data entry and classification) to same-day processing through electronic intake integration. Management visibility improved dramatically — real-time dashboards replaced monthly manual reports, enabling proactive workload balancing and bottleneck identification. The system processed over 15,000 regulatory submissions in its first 18 months of operation. Submitter satisfaction (measured through post-interaction surveys) increased from 3.1/5.0 to 4.3/5.0, primarily driven by improved transparency into submission status. The system passed all security and privacy assessments including a full SA&A at the Protected B level and a Privacy Impact Assessment approved by the Office of the Privacy Commissioner.',
    ARRAY['regulatory', 'workflow', 'case management', 'Angular', '.NET', 'health', 'document management', 'SharePoint']
),

-- 9. CBSA Risk Assessment Engine
(
    'Advance Commercial Information Risk Assessment Engine',
    'Canada Border Services Agency',
    4100000,
    '2022-07 to 2025-06',
    'Myra AI Inc. developed a machine learning-based risk assessment engine for the Canada Border Services Agency (CBSA) that analyzes advance commercial information (customs declarations, cargo manifests, trade data) to identify high-risk shipments for examination at the border. The system supplements the existing targeting process by applying predictive analytics to the high volume of import transactions, enabling CBSA officers to focus examination resources on the shipments most likely to be non-compliant.

The ML pipeline was implemented using Python (scikit-learn, XGBoost, and TensorFlow) on an Amazon SageMaker environment within the CBSA classified cloud enclave. The system processes multiple data streams including CBSA customs declarations (D-series), advance commercial information from carriers and freight forwarders, trade intelligence feeds, historical examination results and seizure data, and open-source commercial data. Feature engineering incorporated over 300 risk indicators spanning importer history, commodity risk profiles, country of origin risk, carrier reliability, value anomalies, and trade pattern deviations.

The project required Top Secret security clearances for all team members and compliance with the Customs Act provisions governing the handling of customs data. A critical challenge was developing models that are effective at identifying non-compliance while minimizing false positives (which waste examination resources) and ensuring that the models do not introduce discriminatory bias based on protected characteristics. We implemented a comprehensive fairness testing framework and conducted an Algorithmic Impact Assessment that determined an Impact Level III classification, requiring external peer review and ongoing human oversight of automated decisions.',
    'The risk assessment engine processed an average of 85,000 import transactions daily, scoring each transaction within 200ms to support real-time targeting decisions. The system improved the examination hit rate (percentage of examined shipments where non-compliance is found) by 42% compared to the previous rules-based targeting approach. False positive rates were reduced by 28%, enabling more efficient allocation of examination resources. The system identified $47M in additional duties and taxes owed in its first year of operation through detection of undervaluation, misclassification, and origin fraud. Detection of health and safety risks (contaminated food products, non-compliant consumer goods, counterfeit pharmaceutical products) improved by 35%. The fairness testing framework confirmed that the models did not exhibit statistically significant bias based on country of origin or importer demographics beyond legitimate risk factors. The Algorithmic Impact Assessment and external peer review were completed successfully, and the system operates under continuous human oversight with quarterly bias audits. CBSA leadership cited the system as a model for responsible AI deployment in a law enforcement context.',
    ARRAY['machine learning', 'risk assessment', 'border security', 'customs', 'predictive analytics', 'Python', 'SageMaker', 'responsible AI']
),

-- 10. TBS Digital Standards Platform
(
    'Government of Canada Digital Standards Compliance Assessment Platform',
    'Treasury Board of Canada Secretariat',
    1650000,
    '2023-09 to 2025-08',
    'Myra AI Inc. developed a platform for the Treasury Board Secretariat to help federal departments assess and demonstrate compliance with the Government of Canada Digital Standards and the Policy on Service and Digital. The platform provides a structured self-assessment framework, evidence repository, maturity scoring, and benchmarking capabilities that enable TBS to monitor digital maturity across the federal government and identify departments requiring targeted support.

The platform was built using Next.js (React) for the front-end with a Python (Django REST Framework) back-end and PostgreSQL database, deployed on the TBS Azure tenant. Key features include a configurable assessment questionnaire engine aligned with the 10 GC Digital Standards (Design with Users, Iterate and Improve Frequently, Work in the Open, Use Open Standards and Solutions, etc.), an evidence repository where departments upload supporting documentation linked to specific standards, automated maturity scoring with weighted criteria and benchmarking against government-wide averages, a reporting dashboard with drill-down capability from government-wide overview to individual department to specific standard, and an action planning module that helps departments develop improvement roadmaps.

The project required extensive stakeholder engagement across TBS internal teams (OCIO, Digital Policy, Service Policy) and pilot departments. A significant design challenge was creating an assessment framework that is rigorous enough to produce meaningful and comparable scores while being flexible enough to accommodate the diverse contexts of departments ranging from 200-person agencies to 40,000-person departments. Our UX team conducted 45 user interviews and 8 usability testing sessions with departmental CIOs, digital directors, and assessment practitioners to refine the assessment experience.',
    'The platform was adopted by 68 federal departments and agencies in its first assessment cycle, achieving 94% participation (compared to 45% response rates for the previous spreadsheet-based assessment approach). Assessment completion time was reduced from an average of 6 weeks (legacy spreadsheet process) to 2 weeks due to streamlined workflows and an intuitive interface. The evidence repository collected over 3,400 evidence items, creating an unprecedented knowledge base of digital practices across the federal government. TBS used the benchmarking data to identify 12 departments requiring targeted digital transformation support, resulting in focused coaching programs. Government-wide digital maturity scores provided a baseline against which progress is now measured annually. The platform''s action planning module generated 285 improvement initiatives across departments, with TBS reporting a 15% improvement in average digital maturity scores in the second assessment cycle. Departmental user satisfaction averaged 4.1/5.0, with particular praise for the intuitive interface and the ability to learn from other departments'' practices through anonymized benchmarking. The platform was recognized with a TBS Innovation Award.',
    ARRAY['digital standards', 'compliance', 'assessment', 'Next.js', 'Python', 'Django', 'policy', 'maturity model', 'governance']
);
