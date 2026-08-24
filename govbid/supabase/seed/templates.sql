-- ============================================================================
-- GovBid AI — Proposal Section Templates Seed
-- B18: 40+ proposal section templates for Canadian government proposals
-- ============================================================================

-- Uses the `templates` table from migration 003_system_schema.sql.
-- Category values must match the CHECK constraint: executive_summary, technical_approach,
-- management_approach, past_performance, pricing, staffing, risk_mitigation,
-- quality_assurance, transition_plan, other.

-- =========================================================================
-- EXECUTIVE SUMMARY (5 templates)
-- =========================================================================

INSERT INTO templates (title, category, content, naics_codes, department_tags) VALUES

-- 1. General IT Services Executive Summary
(
    'General IT Services Executive Summary',
    'executive_summary',
    '[Company Name] is pleased to submit this proposal in response to [Solicitation Number] for the provision of Information Technology Professional Services to [Department Name]. With over [X] years of experience delivering IT solutions to the Government of Canada, we are uniquely positioned to provide the full spectrum of services required under this contract.

Our understanding of the requirement centres on the need for a reliable, security-cleared IT services partner that can provide skilled resources across multiple disciplines — including application development, infrastructure management, cybersecurity, data analytics, and project management — while maintaining the flexibility to scale resources up or down in response to evolving departmental priorities.

We propose a delivery model built on three pillars: quality personnel, proven methodology, and responsive management. Our resource pool includes over [X] professionals holding active Government of Canada security clearances at the Reliability, Secret, and Top Secret levels. Each resource undergoes a rigorous vetting process that evaluates not only technical competency but also experience working within federal environments, familiarity with GC policies and standards (including ITSG-33, the Directive on Security Management, and the Policy on Service and Digital), and the ability to integrate seamlessly into client teams.

Our project delivery methodology is aligned with industry best practices including Agile (Scrum, Kanban, SAFe), PMBOK, PRINCE2, and ITIL, and is tailored to meet the specific governance and reporting requirements of each engagement. We maintain ISO 27001 certification for information security management and CMMI Level 3 maturity for software development, providing assurance that our processes meet the highest standards of quality and security.

From a management perspective, we assign a dedicated Client Relationship Manager and a Task Authority for each work stream. Our governance framework includes weekly status reporting, monthly executive dashboards, and quarterly business reviews to ensure alignment between service delivery and departmental objectives. We leverage integrated project management tools that provide real-time visibility into resource utilization, milestone tracking, and financial status.

Our pricing reflects a commitment to delivering best value to the Crown. We offer competitive blended rates that account for the seniority, specialization, and clearance level of each resource category, with volume discounts applied at defined commitment thresholds. Our rate structure is transparent, with no hidden fees or administrative surcharges.

We are confident that our combination of deep government experience, technical breadth, cleared personnel, and responsive service delivery make [Company Name] the ideal partner for this engagement.',
    ARRAY['541512', '541511', '541519'],
    ARRAY['SSC', 'PSPC', 'TBS', 'ESDC', 'CRA']
),

-- 2. Cloud Migration Executive Summary
(
    'Cloud Migration Executive Summary',
    'executive_summary',
    '[Company Name] is pleased to present this proposal for Cloud Migration Services in response to [Solicitation Number]. We bring extensive experience migrating Government of Canada workloads to GC-approved cloud platforms, having successfully completed [X] migration projects across federal departments including SSC, DND, CRA, and ESDC.

The Government of Canada''s Cloud First adoption strategy, as articulated in the GC Cloud Adoption Strategy and the Directive on Service and Digital, requires departments to evaluate cloud solutions as the preferred delivery model for new IT investments and to develop plans for migrating existing workloads where feasible. We understand that [Department Name] seeks a partner to accelerate this transition while ensuring compliance with the security, privacy, and data residency requirements mandated by the GC Cloud Guardrails and ITSG-33.

Our proposed approach follows a structured five-phase methodology: Discovery and Assessment, Planning and Design, Migration Execution, Optimization, and Steady-State Operations. During the Discovery phase, we employ automated assessment tools (including Azure Migrate, AWS Migration Hub, and custom scripts) to inventory the existing application portfolio, evaluate cloud readiness, identify dependencies, and estimate migration complexity. Each application is categorized using the 7Rs framework (Rehost, Replatform, Refactor, Repurchase, Retire, Retain, Relocate) to determine the optimal migration path.

Our Planning and Design phase produces detailed migration runbooks, network architecture diagrams, security control mappings (aligned to ITSG-33 PBMM profiles), and Identity and Access Management designs that integrate with the GC Enterprise IAM framework. We design landing zones that comply with the GC Cloud Guardrails and implement Infrastructure-as-Code using Terraform and Azure ARM/Bicep templates to ensure repeatable, auditable deployments.

Migration Execution follows a wave-based approach, with applications grouped by dependency, risk, and business priority. Each wave follows a rigorous test-migrate-validate-cutover cycle with defined rollback procedures. We maintain a dedicated Migration Factory with specialized teams for each workload type — virtual machines, databases, containers, and serverless functions.

Post-migration, our Optimization phase right-sizes resources, implements cost management policies (reserved instances, auto-scaling, budget alerts), and tunes performance. Our Steady-State Operations team provides ongoing monitoring, patching, backup management, and incident response, with SLAs aligned to departmental service level targets.

We are committed to knowledge transfer throughout the engagement, ensuring that [Department Name] staff develop the skills and confidence to manage their cloud environment independently.',
    ARRAY['541512', '541519', '518210'],
    ARRAY['SSC', 'PSPC', 'TBS', 'DND', 'CRA']
),

-- 3. Cybersecurity Services Executive Summary
(
    'Cybersecurity Services Executive Summary',
    'executive_summary',
    '[Company Name] respectfully submits this proposal for Cybersecurity Services in response to [Solicitation Number]. Our firm has been providing cybersecurity assessment, implementation, and managed security services to the Government of Canada for over [X] years, with particular expertise in the application of the ITSG-33 security control framework, the Canadian Centre for Cyber Security (CCCS) guidelines, and the Treasury Board Policy on Government Security.

We understand that [Department Name] requires a cybersecurity partner capable of providing comprehensive services spanning security architecture review, vulnerability assessment and penetration testing, security monitoring and incident response, security awareness training, and compliance assessment against GC security standards. The threat landscape facing the Government of Canada continues to evolve rapidly, with nation-state actors, cybercriminal organizations, and insider threats presenting persistent risks to federal information systems and the data entrusted to the Crown by Canadian citizens.

Our proposed approach is grounded in a defence-in-depth strategy that addresses security across all layers — perimeter, network, endpoint, application, and data. We employ the NIST Cybersecurity Framework (Identify, Protect, Detect, Respond, Recover) as our overarching methodology, with specific controls mapped to ITSG-33 security profiles (PBMM, Protected B Medium Integrity Medium Availability, and higher classifications where required).

Our Security Operations Centre operates 24/7/365 with analysts holding active Secret and Top Secret clearances. We leverage a technology stack that includes enterprise SIEM (Splunk, Microsoft Sentinel), endpoint detection and response (CrowdStrike, Microsoft Defender for Endpoint), network detection (Darktrace, Vectra), and vulnerability management (Tenable, Qualys) — all deployed in compliance with GC data residency requirements. Our incident response team maintains an average response time of under 15 minutes for critical security events and follows the CCCS-aligned incident handling procedures.

All cybersecurity assessments are conducted in accordance with the OWASP Testing Guide, the PTES (Penetration Testing Execution Standard), and ITSG-31 (User Authentication Guidance for IT Systems), and are delivered by professionals holding CISSP, CISM, OSCP, GIAC, and CEH certifications. Assessment reports include risk-rated findings, remediation recommendations with estimated effort, and executive summaries suitable for presentation to departmental security governance committees.

We are prepared to commence work within [X] business days of contract award and to ramp to full operational capability within [X] weeks.',
    ARRAY['541512', '541519', '561621'],
    ARRAY['CSE', 'SSC', 'DND', 'RCMP', 'CBSA', 'CSIS']
),

-- 4. Data Analytics Executive Summary
(
    'Data Analytics Executive Summary',
    'executive_summary',
    '[Company Name] is pleased to submit this proposal for Data Analytics and Business Intelligence Services in response to [Solicitation Number]. We specialize in helping Government of Canada departments transform raw data into actionable intelligence through modern analytics platforms, data engineering, advanced analytics, and artificial intelligence solutions.

The Government of Canada''s Data Strategy Roadmap and the Directive on Open Government emphasize the importance of leveraging data as a strategic asset. [Department Name] recognizes that effective data management, analytics, and AI capabilities are essential to improving service delivery, enhancing policy development, and demonstrating accountability to Canadians. Our understanding of this requirement is that the department seeks a partner to design, build, and operationalize a modern data analytics ecosystem that enables self-service analytics while maintaining robust data governance and security.

Our proposed approach begins with a comprehensive Data Maturity Assessment that evaluates the current state of data management practices, technology infrastructure, analytics capabilities, and organizational readiness. Using our proprietary Data Maturity Model — aligned with the TBS Data Quality Framework and the DAMA-DMBOK — we identify gaps and prioritize investments that deliver the greatest impact.

Our Data Engineering team designs and implements modern data architectures using cloud-native services on GC-approved platforms. We build data pipelines using Apache Spark, Azure Data Factory, AWS Glue, and dbt, ensuring that data is ingested, cleansed, transformed, and made available in a timely and reliable manner. Our designs follow Data Mesh and Data Lakehouse principles where appropriate, enabling federated ownership while maintaining centralized governance.

For analytics and visualization, we deliver solutions using Power BI, Tableau, and custom Python/R dashboards — integrated with departmental data catalogues (Azure Purview, AWS Glue Data Catalog) to ensure discoverability and lineage tracking. Our Advanced Analytics practice builds predictive models, natural language processing solutions, and computer vision applications using responsible AI principles aligned with the GC Algorithmic Impact Assessment requirements and the Directive on Automated Decision-Making.

All solutions are designed with bilingual (English/French) interfaces and comply with GC accessibility standards (WCAG 2.1 AA) and data classification requirements under the Policy on Government Security.',
    ARRAY['541512', '541519', '518210', '541690'],
    ARRAY['STATCAN', 'CRA', 'ESDC', 'HC', 'IRCC', 'TBS']
),

-- 5. Application Modernization Executive Summary
(
    'Application Modernization Executive Summary',
    'executive_summary',
    '[Company Name] submits this proposal for Application Modernization Services in response to [Solicitation Number]. Our firm has extensive experience helping Government of Canada departments modernize legacy application portfolios, with a track record of successful modernization projects across COBOL, PowerBuilder, Oracle Forms, .NET Framework, and Java EE legacy platforms.

[Department Name] maintains a portfolio of mission-critical applications, many of which were developed decades ago using technologies that are now approaching or have reached end-of-life. These legacy systems present growing risks — including security vulnerabilities due to unpatched software, inability to integrate with modern platforms, reliance on a shrinking pool of specialists with legacy skills, escalating maintenance costs, and poor user experience that reduces productivity and citizen satisfaction. The GC Digital Standards and the Policy on Service and Digital mandate that departments adopt modern, user-centred, accessible, and secure digital services.

Our Application Modernization methodology follows a proven four-stage process: Assess, Strategize, Execute, and Optimize. During Assessment, we conduct a deep-dive analysis of each application including code quality analysis (using SonarQube, CAST, and custom static analysis), dependency mapping, data model review, integration point cataloguing, and user experience evaluation. We interview stakeholders to understand business context, pain points, and future requirements.

In the Strategize phase, we develop a modernization roadmap that considers multiple approaches for each application: containerization (lift-and-shift to Kubernetes), re-platforming (e.g., migrating from Oracle Forms to a modern web framework), refactoring (decomposing monoliths into microservices), or full re-write using cloud-native architectures. Our recommendations balance risk, cost, timeline, and strategic value, and are presented in a business case format suitable for TBS investment approval processes.

During Execution, we employ Agile delivery practices with two-week sprints, continuous integration and delivery pipelines, automated testing (unit, integration, performance, security), and iterative stakeholder feedback. Our architecture designs follow the GC Enterprise Architecture Framework, the API-first principles of the GC API Store, and security controls mandated by ITSG-33. We ensure bilingual support (Official Languages Act compliance), accessibility (WCAG 2.1 AA), and responsive design across all modernized applications.

The Optimize phase ensures the modernized applications perform as expected in production, with monitoring dashboards, alerting, and iterative performance tuning. We provide knowledge transfer and documentation to enable long-term sustainment by departmental teams.',
    ARRAY['541511', '541512', '541519'],
    ARRAY['SSC', 'CRA', 'ESDC', 'DND', 'IRCC', 'PSPC']
);


-- =========================================================================
-- TECHNICAL APPROACH (8 templates)
-- =========================================================================

INSERT INTO templates (title, category, content, naics_codes, department_tags) VALUES

-- 6. Agile Development Methodology
(
    'Agile Development Methodology',
    'technical_approach',
    'Our Agile development methodology is purpose-built for Government of Canada environments, combining the flexibility and responsiveness of iterative delivery with the governance, documentation, and oversight requirements that federal departments demand. We draw from Scrum, Kanban, and the Scaled Agile Framework (SAFe) to create a tailored approach for each engagement.

Sprint Structure and Cadence: We operate on two-week sprint cycles, beginning with Sprint Planning where the Product Owner (typically a departmental representative) prioritizes the backlog and the development team estimates and commits to a set of user stories. Daily stand-ups (15 minutes) maintain team alignment and surface impediments. Sprint Reviews provide stakeholders with working demonstrations of completed features, and Sprint Retrospectives drive continuous process improvement.

Backlog Management: User stories are written in collaboration with departmental stakeholders following the INVEST criteria (Independent, Negotiable, Valuable, Estimable, Small, Testable). Acceptance criteria are defined for every story and include functional requirements, Official Languages requirements (all user-facing content in English and French), accessibility requirements (WCAG 2.1 AA), and security considerations. Stories are estimated using story points with Planning Poker, and velocity is tracked to enable reliable forecasting.

Definition of Done: Our Definition of Done is comprehensive and non-negotiable: code is peer-reviewed and merged to the main branch; unit tests achieve minimum 80% code coverage; integration tests pass; security scans (SAST via SonarQube, DAST via OWASP ZAP) show no critical or high findings; the feature meets all acceptance criteria including bilingual and accessibility requirements; technical documentation is updated; and the Product Owner has accepted the increment.

Quality Assurance: Quality is embedded throughout the development lifecycle, not deferred to a separate phase. Our QA strategy includes test-driven development (TDD), automated regression testing, exploratory testing, performance testing (using JMeter or k6), and accessibility testing (using axe-core, NVDA, and manual screen reader testing). We maintain dedicated QA resources within each Agile team to ensure continuous quality oversight.

Governance and Reporting: We understand that Agile delivery does not mean ungoverned delivery. Our governance framework includes weekly status reports to the Technical Authority, monthly executive dashboards with burndown charts and KPI tracking, and quarterly release planning sessions that align development priorities with departmental business plans. We use Azure DevOps or Jira (per departmental preference) for backlog management, sprint tracking, and reporting, with dashboards accessible to all stakeholders.

DevSecOps Integration: Our Agile teams operate within a DevSecOps framework that automates build, test, and deployment pipelines. Code commits trigger automated builds, unit tests, code quality checks, and security scans. Successful builds are automatically deployed to development and staging environments, with promotion to production following approval gates defined by the departmental change management process.',
    ARRAY['541511', '541512'],
    ARRAY['SSC', 'PSPC', 'TBS', 'CRA', 'ESDC']
),

-- 7. Cloud Architecture (AWS/Azure GovCloud)
(
    'Cloud Architecture — GC-Approved Cloud Platforms',
    'technical_approach',
    'Our cloud architecture approach is designed to deliver secure, scalable, and cost-effective solutions on Government of Canada approved cloud platforms — primarily Microsoft Azure and Amazon Web Services (AWS) — while ensuring full compliance with the GC Cloud Guardrails, ITSG-33 security controls, and data residency requirements.

Landing Zone Design: We design cloud landing zones that implement the GC Cloud Guardrails as foundational controls. This includes network segmentation using hub-and-spoke or mesh topologies with centralized egress through managed firewalls (Azure Firewall, AWS Network Firewall), encryption at rest and in transit using Canadian-hosted key management services, identity federation with the GC Enterprise IAM framework (using Azure AD/Entra ID or AWS IAM Identity Center), and comprehensive logging and monitoring to a centralized SIEM. Our landing zones are deployed using Infrastructure-as-Code (Terraform, Azure Bicep, AWS CloudFormation) stored in version control repositories, ensuring repeatability, auditability, and compliance drift detection.

Network Architecture: We implement a zero-trust network architecture that assumes no implicit trust based on network location. All communications are encrypted using TLS 1.2+ and authenticated using certificate-based mutual TLS where appropriate. Network security groups, web application firewalls (Azure WAF, AWS WAF), and DDoS protection services are configured according to the application threat model. Connectivity to GC on-premises networks is established via ExpressRoute or AWS Direct Connect through GC-approved network service providers, with IPSec VPN as a backup path.

Compute and Container Strategy: We leverage managed container orchestration services (Azure Kubernetes Service, Amazon EKS) for microservices workloads, with pod security policies, network policies, and image scanning (using Trivy, Prisma Cloud) to maintain security posture. For serverless workloads, we use Azure Functions or AWS Lambda with VPC integration to ensure network isolation. Virtual machine workloads are deployed using hardened images based on CIS benchmarks and the CCCS-published hardening guides.

Data Architecture: Data classification drives our storage and protection strategy. Protected B data is stored exclusively in Canadian data centre regions with encryption using customer-managed keys stored in dedicated HSMs (Azure Dedicated HSM, AWS CloudHSM). Database services (Azure SQL, Amazon RDS/Aurora, Azure Cosmos DB, Amazon DynamoDB) are configured with automated backups, point-in-time recovery, geo-redundancy within Canada, and Transparent Data Encryption. Data Loss Prevention policies monitor for sensitive data exfiltration.

Monitoring and Operations: We implement a comprehensive observability stack including infrastructure monitoring (Azure Monitor, Amazon CloudWatch), application performance monitoring (Application Insights, AWS X-Ray), log aggregation and analysis (Azure Log Analytics, Amazon CloudWatch Logs), and automated alerting with escalation procedures. Dashboards provide real-time visibility into system health, performance, cost, and security posture. Runbooks and automated remediation scripts are developed for common operational scenarios.',
    ARRAY['541512', '518210', '541519'],
    ARRAY['SSC', 'TBS', 'DND', 'CRA', 'PSPC']
),

-- 8. Cybersecurity Framework (ITSG-33/CCCS)
(
    'Cybersecurity Framework — ITSG-33 and CCCS Alignment',
    'technical_approach',
    'Our cybersecurity technical approach is grounded in the IT Security Risk Management framework defined by ITSG-33 and the operational guidance published by the Canadian Centre for Cyber Security (CCCS). We implement a comprehensive security program that addresses all phases of the system development lifecycle and maintains continuous compliance with the security profile assigned to each system.

Security Assessment and Authorization (SA&A): We follow the ITSG-33 SA&A process, supporting departments through the complete lifecycle from security categorization through authority to operate. Our approach begins with a Business Impact Analysis to determine the security categorization (Confidentiality, Integrity, Availability) of the system and its information assets. Based on the resulting security profile (typically Protected B / Medium Integrity / Medium Availability for most GC systems), we select and tailor the applicable security control baseline from the ITSG-33 catalogue.

Security Control Implementation: We implement security controls across all control families — Access Control (AC), Audit and Accountability (AU), Configuration Management (CM), Identification and Authentication (IA), Incident Response (IR), System and Communications Protection (SC), System and Information Integrity (SI), and others as applicable. For cloud-hosted systems, we map ITSG-33 controls to the native security services provided by the cloud service provider, documenting the shared responsibility model and identifying any control gaps that require compensating controls or customer-managed implementations.

Threat Modelling: We conduct threat modelling using the STRIDE methodology (Spoofing, Tampering, Repudiation, Information Disclosure, Denial of Service, Elevation of Privilege) during the design phase of every project. Threat models are documented using data flow diagrams that identify trust boundaries, data stores, external entities, and communication channels. Identified threats are mitigated through architectural decisions, security control selection, and secure coding practices.

Vulnerability Management: Our vulnerability management program includes automated vulnerability scanning (Tenable Nessus, Qualys) on a minimum weekly cadence, with critical and high-severity findings remediated within 48 hours and 7 days respectively. Web application vulnerability assessments follow the OWASP Testing Guide and include both automated scanning (OWASP ZAP, Burp Suite) and manual testing by certified penetration testers (OSCP, GIAC). All findings are tracked in a centralized risk register with risk ratings, remediation plans, and target closure dates.

Security Monitoring and Incident Response: We implement continuous security monitoring using a SIEM platform (Splunk or Microsoft Sentinel) that aggregates logs from all system components — firewalls, web application firewalls, operating systems, applications, databases, and identity providers. Correlation rules and machine learning-based anomaly detection identify potential security incidents, which are triaged and responded to following the CCCS-aligned Incident Response Plan. The plan defines severity classifications, escalation procedures, communication protocols (including mandatory reporting to the GC Cyber Centre for significant incidents), containment and eradication procedures, and post-incident review processes.',
    ARRAY['541512', '541519', '561621'],
    ARRAY['CSE', 'SSC', 'DND', 'RCMP', 'TBS', 'CBSA']
),

-- 9. Data Migration Approach
(
    'Data Migration Approach',
    'technical_approach',
    'Our data migration approach is designed to ensure the accurate, complete, and secure transfer of data from legacy systems to target platforms while maintaining data integrity, minimizing operational disruption, and ensuring compliance with Government of Canada data management policies including the Directive on Open Government and the Policy on Government Security.

Migration Planning: We begin with a comprehensive data profiling and assessment phase that inventories all data sources, characterizes data quality (completeness, accuracy, consistency, timeliness, validity), documents data lineage, and identifies transformation requirements. We engage with data stewards and subject matter experts to validate business rules, resolve data quality issues, and define the target data model. The Migration Plan documents the migration scope, approach (big-bang vs. phased), sequence, dependencies, resource requirements, risk mitigation strategies, rollback procedures, and success criteria.

Data Mapping and Transformation: We develop detailed source-to-target data mapping specifications that document every field transformation, including data type conversions, value mappings (code tables, reference data), concatenation/splitting rules, default value assignments, and derived field calculations. Mapping specifications are reviewed and approved by departmental data stewards before implementation. We implement transformations using ETL/ELT tools (Azure Data Factory, AWS Glue, Apache Spark, Informatica, or Talend, per departmental preference) with automated data quality checks embedded at each stage of the pipeline.

Migration Execution: Our migration execution follows a rigorous multi-cycle approach. We conduct a minimum of three migration cycles before the final production migration: an initial proof-of-concept migration with a representative data subset to validate the migration architecture and transformation logic; a full-volume rehearsal migration to verify performance, identify edge cases, and refine the migration runbook; and a dress rehearsal that simulates the complete production migration including cutover procedures, rollback testing, and timing validation. Each cycle includes comprehensive reconciliation reporting that compares record counts, key field values, and aggregate totals between source and target.

Data Validation and Reconciliation: Our validation framework operates at three levels. Technical validation confirms that all records have been extracted, transformed, and loaded without errors, using automated reconciliation scripts that compare checksums, record counts, and sample data between source and target. Business validation engages departmental users to verify that migrated data is accurate and usable in the context of their business processes, using pre-defined test scenarios and validation reports. Compliance validation confirms that data classification labels, retention schedules, and access controls have been correctly applied in the target environment.

Data Security During Migration: All data in transit is encrypted using TLS 1.2+ and data at rest in staging environments is encrypted using AES-256. Migration infrastructure is deployed within the departmental security boundary, and access is restricted to authorized migration team members with appropriate security clearances. Detailed audit logs capture all data access and transformation activities. Sensitive data elements (PII, Protected B) are identified and subject to enhanced controls including masking in non-production environments.',
    ARRAY['541512', '541519', '518210'],
    ARRAY['SSC', 'CRA', 'ESDC', 'IRCC', 'DND']
),

-- 10. API Integration Approach
(
    'API Integration Approach',
    'technical_approach',
    'Our API integration approach enables secure, standards-based interoperability between government systems, aligned with the GC API Standards, the GC Enterprise Architecture Framework, and the principles of the GC Digital Exchange Platform. We design, develop, and manage APIs that enable departmental systems to share data and services efficiently while maintaining security, privacy, and performance.

API Design Principles: We follow an API-first design philosophy where APIs are treated as first-class products with clear contracts, versioning, documentation, and lifecycle management. All APIs are designed as RESTful services following the GC API Standards — using standard HTTP methods, JSON payloads, consistent error handling, HATEOAS links for discoverability, and OpenAPI 3.0 specifications as the single source of truth. For real-time streaming or event-driven integration patterns, we design AsyncAPI-based specifications using message brokers (Apache Kafka, RabbitMQ, or Azure Service Bus).

Security: API security follows a defence-in-depth approach. Authentication and authorization are implemented using OAuth 2.0 and OpenID Connect, integrated with the departmental identity provider. API keys are used for machine-to-machine integrations with automated rotation policies. All API traffic is encrypted using TLS 1.2+ with certificate pinning for sensitive integrations. API gateways (Azure API Management, AWS API Gateway, or Kong) enforce rate limiting, request validation, IP allowlisting, and threat protection (SQL injection, XML external entity attacks). Sensitive data elements in API payloads are identified and protected according to their classification level.

API Gateway and Management: We deploy and configure API gateway infrastructure that provides centralized policy enforcement, traffic management, analytics, and developer experience. The gateway serves as the single entry point for all API consumers, applying consistent authentication, authorization, rate limiting, caching, and logging policies. A developer portal provides API documentation (auto-generated from OpenAPI specs), interactive testing (Swagger UI), onboarding workflows, and API key self-service management. Analytics dashboards track API usage, latency, error rates, and consumer behaviour.

Integration Patterns: We implement a variety of integration patterns depending on the requirements of each use case. Request-response patterns for synchronous queries and transactions; publish-subscribe patterns for event-driven architectures; batch file transfer for legacy system integration; saga patterns for distributed transactions across microservices; and circuit breaker patterns for resilience when integrating with external or unreliable services. We leverage enterprise integration platforms (MuleSoft, Azure Logic Apps, Apache Camel) where the complexity of the integration landscape warrants a centralized integration layer.

Testing and Monitoring: API testing is automated within the CI/CD pipeline and includes contract testing (using Pact), functional testing, load testing (k6, JMeter), and security testing (OWASP API Security Top 10). Runtime monitoring captures latency, throughput, error rates, and availability metrics, with automated alerting for SLA breaches. Distributed tracing (using OpenTelemetry) provides end-to-end visibility across API call chains.',
    ARRAY['541511', '541512', '541519'],
    ARRAY['SSC', 'TBS', 'CRA', 'ESDC', 'PSPC']
),

-- 11. DevSecOps Pipeline
(
    'DevSecOps Pipeline',
    'technical_approach',
    'Our DevSecOps approach integrates security into every stage of the software delivery pipeline, shifting security left to detect and remediate vulnerabilities early in the development lifecycle while automating compliance checks and audit evidence collection. This approach aligns with the GC Cloud Guardrails, ITSG-33 security controls for System and Information Integrity (SI) and Configuration Management (CM), and the CCCS guidance on secure software development.

Pipeline Architecture: Our CI/CD pipeline is built using industry-standard tools configured to meet Government of Canada security requirements. Source code is managed in Git repositories (Azure DevOps, GitLab, or GitHub Enterprise, per departmental preference) with branch protection rules requiring peer review, automated checks, and signed commits. The pipeline orchestrator (Azure Pipelines, GitLab CI, GitHub Actions, or Jenkins) triggers automated builds on every commit to feature branches and merge requests.

Build Stage: The build stage compiles source code, resolves dependencies from approved artifact repositories (not directly from public registries), and generates build artifacts. Software Composition Analysis (SCA) tools (Snyk, Dependabot, or OWASP Dependency-Check) scan all third-party dependencies for known vulnerabilities (CVEs) and licence compliance issues. Build artifacts are signed and stored in an artifact repository (Azure Artifacts, JFrog Artifactory, Nexus) with immutable versioning.

Test Stage: Automated testing executes in parallel to maximize feedback speed. Unit tests validate individual components with a minimum 80% code coverage threshold. Integration tests verify component interactions using containerized test environments. End-to-end tests validate complete user workflows. Performance tests establish baseline response times and throughput. Accessibility tests (axe-core) verify WCAG 2.1 AA compliance. All test results are captured and reported with trend analysis.

Security Stage: Static Application Security Testing (SAST) using SonarQube or Checkmarx scans source code for security vulnerabilities, code smells, and quality issues. Container image scanning (Trivy, Prisma Cloud) verifies base images and layers against vulnerability databases. Infrastructure-as-Code scanning (Checkov, tfsec) validates Terraform and CloudFormation templates against security policies and GC Cloud Guardrails. Dynamic Application Security Testing (DAST) using OWASP ZAP scans deployed applications in staging environments. Findings above defined severity thresholds block pipeline progression.

Deployment Stage: Deployments follow a blue-green or canary strategy to minimize downtime and risk. Infrastructure changes are applied through Terraform with plan/apply approval gates. Application deployments use Helm charts for Kubernetes or native deployment services for serverless. Smoke tests validate core functionality post-deployment. Automated rollback triggers on health check failures.

Compliance and Audit: The pipeline generates a complete audit trail of every build, test, scan, and deployment. Compliance-as-Code policies (Open Policy Agent, Azure Policy, AWS Config Rules) continuously validate the runtime environment against the approved security baseline. Compliance dashboards provide evidence for SA&A assessments and audit requests.',
    ARRAY['541511', '541512', '541519'],
    ARRAY['SSC', 'TBS', 'DND', 'CSE', 'CRA']
),

-- 12. AI/ML Solution Architecture
(
    'AI/ML Solution Architecture',
    'technical_approach',
    'Our AI/ML solution architecture is designed to deliver responsible, explainable, and effective artificial intelligence and machine learning capabilities to Government of Canada departments, fully aligned with the Directive on Automated Decision-Making, the Algorithmic Impact Assessment (AIA) requirements, and the GC Responsible Use of AI guidelines.

Responsible AI Framework: Before any model development begins, we conduct an Algorithmic Impact Assessment (AIA) as required by the Directive on Automated Decision-Making. The AIA evaluates the potential impact of the automated decision system on individuals and communities, determining the required Impact Level (I through IV) and the corresponding transparency, quality assurance, and recourse obligations. Our Responsible AI Framework ensures that all models are developed with fairness, transparency, accountability, and privacy as core design principles.

ML Pipeline Architecture: We implement end-to-end ML pipelines using managed services on GC-approved cloud platforms. The pipeline includes data ingestion and preparation (Azure Data Factory/AWS Glue), feature engineering and feature store (Azure ML Feature Store, Amazon SageMaker Feature Store), model training and experimentation (Azure ML, Amazon SageMaker), model evaluation and validation, model registry and versioning (MLflow), and model deployment and monitoring. All pipeline components are orchestrated using Infrastructure-as-Code and are reproducible from source control.

Model Development: Our data scientists follow a structured experimentation process. Problem framing defines the business question, success metrics, and constraints. Exploratory data analysis characterizes the dataset, identifies biases, and informs feature selection. Baseline models establish performance benchmarks. Iterative experimentation tests multiple algorithms, architectures, and hyperparameter configurations with rigorous cross-validation. Model evaluation assesses not only predictive performance (accuracy, precision, recall, F1, AUC) but also fairness metrics (demographic parity, equalized odds) across protected groups.

Bias Detection and Mitigation: We implement bias detection at three stages: pre-processing (examining training data for representation imbalances), in-processing (using fairness-aware training algorithms), and post-processing (adjusting model outputs to reduce discriminatory impact). Fairness dashboards provide ongoing visibility into model behaviour across demographic groups, and automated alerts trigger when fairness metrics drift below defined thresholds.

Model Deployment and Monitoring: Models are deployed as containerized microservices behind API endpoints with versioning, A/B testing capability, and automated scaling. Model monitoring tracks prediction accuracy, feature drift, concept drift, and fairness metrics in production. Automated retraining pipelines trigger when performance degrades below defined thresholds. All model predictions are logged with explanations (generated using SHAP or LIME) to support transparency and audit requirements.

Privacy and Security: We implement privacy-preserving techniques including differential privacy for aggregate statistics, data minimization in feature engineering, and encryption of all data at rest and in transit. Models trained on Protected B data are deployed within the departmental security boundary with access controls enforced through the departmental IAM framework. Model artifacts are classified at the same level as the training data.',
    ARRAY['541512', '541519', '541715', '518210'],
    ARRAY['STATCAN', 'CRA', 'ESDC', 'IRCC', 'HC', 'CBSA']
),

-- 13. Infrastructure Modernization
(
    'Infrastructure Modernization',
    'technical_approach',
    'Our infrastructure modernization approach transforms legacy on-premises environments into modern, automated, cloud-enabled platforms that improve reliability, security, scalability, and cost-effectiveness. We align our approach with the Government of Canada IT Infrastructure Strategic Plan, the GC Cloud Adoption Strategy, and the SSC Enterprise Infrastructure Services framework.

Assessment and Baselining: We begin with a comprehensive infrastructure assessment that inventories all hardware, software, network, and storage assets; documents current configurations, dependencies, and interconnections; evaluates capacity utilization and performance baselines; identifies end-of-life and end-of-support components; and assesses compliance with current security standards (ITSG-33, CCCS hardening guides). This assessment leverages automated discovery tools (ServiceNow Discovery, Azure Migrate, AWS Application Discovery Service) supplemented by manual validation with infrastructure teams.

Modernization Strategy: Based on the assessment, we develop a modernization roadmap that addresses four key dimensions. Platform modernization migrates workloads from aging hardware to virtualized, containerized, or cloud-native platforms. Network modernization implements software-defined networking, micro-segmentation, and zero-trust network architecture. Storage modernization consolidates and tiers storage based on data classification and access patterns. Operations modernization introduces infrastructure automation, monitoring, and self-healing capabilities.

Infrastructure as Code: All infrastructure is defined, provisioned, and managed through code using Terraform (our primary IaC tool), supplemented by Ansible for configuration management and Packer for image building. IaC templates are stored in version control, peer-reviewed, and deployed through CI/CD pipelines with approval gates. This approach ensures that infrastructure is repeatable, auditable, and drift-free. Compliance policies are codified using Open Policy Agent (OPA) and automatically enforced during the deployment pipeline.

Container Platform: For applications suitable for containerization, we deploy and manage Kubernetes clusters (Azure AKS, Amazon EKS, or on-premises using Red Hat OpenShift) with enterprise-grade security, networking, and observability. Our Kubernetes platform includes namespace-based multi-tenancy, network policies for micro-segmentation, pod security policies, image scanning and admission control, persistent storage provisioning, service mesh (Istio or Linkerd) for traffic management and mTLS, and centralized logging and monitoring.

Observability and Automation: We implement a comprehensive observability platform that provides infrastructure monitoring (CPU, memory, disk, network), application performance monitoring, log aggregation and analysis, distributed tracing, and synthetic monitoring. Runbook automation handles common operational tasks (patching, backup validation, certificate renewal, scaling) without human intervention, with escalation to on-call engineers for anomalous conditions. This approach typically reduces operational toil by 40-60% and improves mean-time-to-resolution for incidents by 50% or more.',
    ARRAY['541512', '541513', '518210', '541519'],
    ARRAY['SSC', 'DND', 'CRA', 'PSPC', 'TBS']
);


-- =========================================================================
-- MANAGEMENT APPROACH (6 templates)
-- =========================================================================

INSERT INTO templates (title, category, content, naics_codes, department_tags) VALUES

-- 14. Project Management (PMBOK/Prince2)
(
    'Project Management Framework',
    'management_approach',
    'Our project management framework integrates best practices from PMBOK (Project Management Body of Knowledge) and PRINCE2 (Projects IN Controlled Environments), tailored for the Government of Canada project governance context. All project managers assigned to this engagement hold PMP and/or PRINCE2 Practitioner certifications and have a minimum of five years of experience managing IT projects within federal departments.

Project Governance: We establish a governance structure that aligns with departmental project oversight frameworks and TBS project management policies. The governance hierarchy typically includes a Project Steering Committee (meeting monthly or as needed for decision-making and issue escalation), a Project Working Group (meeting bi-weekly for operational coordination), and daily team stand-ups for execution-level coordination. Terms of reference, escalation procedures, and decision-making authorities are documented and agreed during the project initiation phase.

Planning and Scheduling: We develop comprehensive project plans using Microsoft Project or equivalent scheduling tools, with Work Breakdown Structures (WBS) decomposed to work packages of two weeks or less. Critical path analysis identifies schedule risks, and resource levelling ensures realistic assignments. For Agile delivery streams, we maintain a release-level roadmap that aligns sprint-level planning with project milestones and contractual deliverables.

Progress Monitoring and Reporting: We provide regular, transparent reporting on project health. Weekly status reports include progress against plan (Earned Value metrics: CPI, SPI, EAC where applicable), risk and issue status, upcoming milestones, resource utilization, and budget consumption. Monthly executive dashboards provide trend analysis and forecast projections. All reports are delivered in both official languages when required.

Scope Management: We implement a rigorous change control process aligned with the departmental Change Advisory Board (CAB) or equivalent mechanism. Change requests are documented with impact assessments covering scope, schedule, cost, quality, and risk dimensions. Only approved changes are implemented, and the project baseline is updated to reflect approved changes. A Change Log maintains a complete history of all change requests and their disposition.

Stakeholder Management: We develop a Stakeholder Register during project initiation that identifies all stakeholders, assesses their influence and interest, and defines a tailored engagement strategy. Regular stakeholder engagement activities include sprint reviews, user acceptance testing sessions, training workshops, and ad-hoc consultation as needed. We recognize that effective stakeholder management is particularly critical in the GC context, where multiple departmental branches, central agencies, and shared service providers may have legitimate interests in project outcomes.

Lessons Learned: We conduct lessons-learned sessions at key project milestones and at project closeout. Findings are documented in a Lessons Learned Register and shared with the departmental project management community of practice to promote organizational learning.',
    ARRAY['541611', '541512', '541519'],
    ARRAY['PSPC', 'TBS', 'SSC', 'DND', 'CRA', 'ESDC']
),

-- 15. Risk Management Framework
(
    'Risk Management Framework',
    'management_approach',
    'Our risk management framework provides a structured, proactive approach to identifying, assessing, mitigating, and monitoring risks throughout the project lifecycle. This framework aligns with the Treasury Board Framework for the Management of Risk, ISO 31000 (Risk Management), and departmental risk management policies.

Risk Identification: We employ multiple techniques to identify risks comprehensively. During project initiation, we conduct risk identification workshops with key stakeholders using brainstorming, SWOT analysis, and checklist reviews against common GC IT project risk categories (technology, resource, schedule, scope, security, procurement, organizational change, political/policy, and interdependency risks). Throughout project execution, we maintain a standing agenda item for risk identification in all team meetings and retrospectives. We also monitor external risk sources including vendor advisories, CCCS threat bulletins, GC policy changes, and industry publications.

Risk Assessment: Each identified risk is assessed on two dimensions — likelihood (rated 1-5 from Very Low to Very High) and impact (rated 1-5 from Negligible to Critical) across four impact categories: scope/quality, schedule, cost, and reputation/stakeholder confidence. The composite risk score (likelihood x maximum impact) determines the risk priority level: Critical (20-25), High (12-19), Medium (6-11), and Low (1-5). Risk tolerance thresholds are defined with the Project Authority during initiation.

Risk Response Planning: For each risk above the accepted tolerance threshold, we develop a response strategy: Avoid (eliminate the threat by changing the plan), Mitigate (reduce the likelihood or impact), Transfer (shift the impact to a third party through insurance, warranties, or subcontracting), or Accept (acknowledge the risk and develop a contingency plan). Each response strategy includes specific actions, responsible parties, implementation timelines, trigger conditions (for contingency plans), and cost implications. Positive risks (opportunities) are similarly assessed with Exploit, Enhance, Share, or Accept strategies.

Risk Monitoring and Control: The Risk Register is a living document reviewed weekly by the project team and monthly by the Steering Committee. Key Risk Indicators (KRIs) are defined for the highest-priority risks and tracked continuously. Risk trends are analyzed to identify emerging patterns that may indicate systemic issues. The risk management process includes periodic reassessment of all identified risks, scanning for new risks, and evaluation of the effectiveness of implemented response strategies.

Contingency and Management Reserves: We recommend establishing contingency reserves (within the project budget and schedule) proportional to the assessed risk exposure. Contingency usage is tracked and reported, with reserve drawdown triggers and approval authorities defined in the Project Charter. This disciplined approach to contingency management has consistently enabled our projects to deliver within budget and schedule commitments.',
    ARRAY['541611', '541512', '541519'],
    ARRAY['PSPC', 'TBS', 'SSC', 'DND']
),

-- 16. Quality Assurance Plan
(
    'Quality Assurance Plan',
    'management_approach',
    'Our Quality Assurance Plan establishes the processes, standards, and metrics that ensure all deliverables meet the quality expectations of [Department Name] and comply with Government of Canada standards. This plan aligns with ISO 9001 quality management principles and is tailored to the specific requirements of each engagement.

Quality Policy: Our quality policy commits to delivering solutions that are fit for purpose, conform to specifications, comply with all applicable GC standards and policies, and continuously improve through feedback and measurement. Quality is the responsibility of every team member, not a separate function. However, we assign a dedicated Quality Assurance Lead to provide independent oversight and ensure that quality processes are followed consistently.

Quality Standards: All deliverables are produced in compliance with the applicable Government of Canada standards, including: the GC Web Standards (for web-based deliverables), WCAG 2.1 AA (for accessibility), the Standard on Official Languages for Communications and Services (for bilingual content), the GC Standard on Web Interoperability, ITSG-33 (for security-related deliverables), the GC Information Management standards (for documentation), and departmental-specific standards as identified in the Statement of Work.

Quality Control Activities: We implement quality control checkpoints at defined stages of the delivery lifecycle. Design Reviews validate that solution designs meet functional requirements, non-functional requirements, architecture standards, and security controls before development begins. Code Reviews ensure that all code is peer-reviewed by a qualified developer before merging, checking for correctness, security, performance, maintainability, and adherence to coding standards. Testing verifies that deliverables function as specified through unit, integration, system, performance, security, and user acceptance testing. Document Reviews ensure that written deliverables are technically accurate, clearly written, properly formatted, complete, and available in both official languages where required.

Metrics and Measurement: We track quality metrics to provide objective evidence of quality performance and to identify areas for improvement. Key metrics include defect density (defects per function point or per 1000 lines of code), defect removal efficiency (percentage of defects found before delivery to the client), test coverage (percentage of requirements covered by test cases), first-pass acceptance rate (percentage of deliverables accepted without revision), and customer satisfaction scores (collected through periodic surveys and sprint retrospective feedback).

Continuous Improvement: We implement a continuous improvement cycle based on the Plan-Do-Check-Act (PDCA) model. Quality metrics are reviewed monthly to identify trends and areas for improvement. Root cause analysis (using techniques such as the Five Whys and Fishbone diagrams) is conducted for significant quality failures. Improvement actions are tracked to completion and their effectiveness validated. Lessons learned from quality incidents are shared across the team and incorporated into updated processes and checklists.',
    ARRAY['541512', '541511', '541519'],
    ARRAY['PSPC', 'TBS', 'SSC', 'CRA', 'ESDC']
),

-- 17. Change Management Approach
(
    'Change Management Approach',
    'management_approach',
    'Our change management approach ensures that the people side of change is addressed systematically and proactively, enabling successful adoption of new technologies, processes, and ways of working. We follow the ADKAR model (Awareness, Desire, Knowledge, Ability, Reinforcement) as our primary change management framework, supplemented by Kotter''s 8-Step Change Model for organizational-level transformations. This approach aligns with the Government of Canada''s emphasis on people-centred service delivery and digital transformation.

Change Impact Assessment: We begin by conducting a structured change impact assessment that evaluates the magnitude of change across multiple dimensions: business processes (which processes are changing and how), technology (what new tools and systems will users interact with), organizational structure (are roles, reporting relationships, or team compositions changing), job roles (what new skills, behaviours, or responsibilities are required), and culture (does the change require new mindsets, values, or ways of collaborating). The assessment identifies the groups most impacted by the change, their current level of readiness, and the anticipated resistance factors.

Stakeholder Analysis and Engagement: Building on the change impact assessment, we develop a detailed stakeholder analysis that maps each stakeholder group''s level of influence, degree of impact, current awareness and attitude toward the change, and preferred communication channels. This analysis informs a Stakeholder Engagement Plan that defines tailored strategies for building awareness, securing buy-in, and sustaining engagement throughout the project lifecycle. We identify and develop Change Champions within the client organization — respected peers who advocate for the change and provide front-line support to their colleagues.

Communication Plan: Our communication strategy follows the principle that it is impossible to over-communicate during change. We develop a Communication Plan that defines key messages (tailored by audience), delivery channels (email, intranet, town halls, team meetings, videos, newsletters), frequency, and responsible parties. Communications address the "why" (rationale and benefits), "what" (scope and timeline), "how" (what individuals need to do), and "what if" (support resources and feedback mechanisms). All communications are produced in both official languages.

Training and Support: We design and deliver role-based training programs that build the knowledge and skills required to operate effectively in the changed environment. Training is delivered through a blended approach combining instructor-led workshops (in-person or virtual), e-learning modules, quick reference guides, video tutorials, and hands-on practice environments. Post-go-live support includes a dedicated help desk, floor-walking support during the initial transition period, and ongoing refresher training as needed.

Sustainability and Reinforcement: We implement reinforcement mechanisms to ensure that the change is sustained after the project team transitions out. These mechanisms include performance metrics that track adoption and usage, recognition programs for individuals and teams that embrace the new ways of working, feedback channels for continuous improvement, and integration of new processes and tools into departmental standard operating procedures and onboarding programs.',
    ARRAY['541611', '541612', '541618'],
    ARRAY['PSPC', 'TBS', 'ESDC', 'CRA', 'SSC', 'HC']
),

-- 18. Communication Plan
(
    'Communication Plan',
    'management_approach',
    'Our Communication Plan establishes the framework for timely, transparent, and effective communication among all project stakeholders. Effective communication is consistently identified as the single most critical success factor in Government of Canada IT projects, and we invest significant effort in getting it right.

Communication Objectives: Our communication objectives are to ensure that all stakeholders are informed about project progress, risks, issues, and decisions; that project team members have the information they need to perform their work effectively; that the Project Authority and Steering Committee have timely visibility into project health and emerging concerns; that end users are prepared for upcoming changes; and that a clear, consistent narrative about the project''s purpose and benefits is maintained throughout.

Communication Matrix: We define a communication matrix that specifies each communication event, its purpose, audience, format, frequency, owner, and delivery channel. Key communications include:
- Daily Stand-ups (project team, 15 minutes, daily, verbal in MS Teams or in-person)
- Weekly Status Report (Technical Authority and project team, written report, weekly, email with dashboard link)
- Bi-weekly Steering Committee Update (senior management, presentation with written report, bi-weekly, formal meeting)
- Monthly Executive Dashboard (ADM/DG level, one-page visual dashboard, monthly, email and intranet)
- Sprint Reviews (stakeholders and end users, demonstration and discussion, every 2 weeks, virtual or in-person meeting)
- Quarterly Business Review (executive sponsors, comprehensive performance review, quarterly, formal meeting)
- Ad-hoc Issue/Risk Escalation (appropriate authority level, written briefing note, as needed, email and phone)

Official Languages: All written project communications, reports, and deliverables intended for distribution beyond the immediate project team are produced in both English and French simultaneously, in compliance with the Official Languages Act and the Standard on Official Languages for Communications and Services. We maintain bilingual capacity within our project management team to ensure that stakeholders in both language communities receive service and communications in their official language of choice.

Tools and Technology: We leverage collaborative platforms approved for use within the departmental environment, typically Microsoft Teams for real-time communication, SharePoint for document management and collaboration, Azure DevOps or Jira for project tracking and reporting, and Confluence or SharePoint wikis for knowledge management. All tools are configured in compliance with departmental information management and security policies.

Feedback Mechanisms: We establish multiple channels for stakeholder feedback, including sprint retrospectives, stakeholder satisfaction surveys (conducted quarterly), an issues and suggestions inbox, and open-door access to the Project Manager and Client Relationship Manager. All feedback is logged, triaged, and addressed with appropriate follow-up communication to the originator.',
    ARRAY['541611', '541512'],
    ARRAY['PSPC', 'TBS', 'SSC', 'CRA', 'ESDC']
),

-- 19. Resource Management and Staffing
(
    'Resource Management and Staffing Plan',
    'management_approach',
    'Our Resource Management and Staffing Plan describes the approach for sourcing, assigning, managing, and retaining the qualified personnel required to deliver the services described in this proposal. We maintain a robust resource management capability that ensures the right people with the right skills and clearances are available when needed.

Resource Pool: [Company Name] maintains a resource pool of [X]+ IT professionals with active Government of Canada security clearances ranging from Reliability Status through Top Secret. Our resources span all disciplines required for this engagement, including project management, business analysis, solution architecture, software development (full-stack, front-end, back-end), quality assurance, cybersecurity, cloud engineering, data engineering, data science, DevOps, UX/UI design, and technical writing. We augment our full-time employees with a vetted network of subcontractors and partnership firms that extend our capacity and specialized expertise.

Sourcing and Vetting: All resources proposed for Government of Canada engagements undergo a rigorous vetting process. Technical competency is validated through structured interviews, technical assessments, and reference checks with previous GC clients. Experience working in federal environments — including familiarity with GC policies, standards, governance processes, and organizational culture — is a weighted selection criterion. Security clearance status is verified and maintained, with proactive renewal management to avoid gaps. Language proficiency (English and French) is assessed and documented.

Onboarding: New resources assigned to the engagement complete a structured onboarding program that includes project context and objectives briefing, departmental security and information management orientation, development environment setup and access provisioning, code repository and documentation review, introduction to the project team and departmental stakeholders, and review of project-specific processes, standards, and tools. The onboarding timeline is typically three to five business days, after which the resource is expected to contribute productively.

Performance Management: We monitor resource performance through multiple mechanisms: sprint velocity and quality metrics (for development resources), peer feedback, client satisfaction feedback, and quarterly performance reviews. Resources who do not meet performance expectations are provided with coaching and a performance improvement plan. If performance does not improve to satisfactory levels within an agreed timeframe, the resource is replaced at no additional cost to the Crown.

Knowledge Management: We mitigate key-person risk through proactive knowledge management practices. Cross-training ensures that no critical function depends on a single individual. Technical documentation, architecture decision records, runbooks, and operational procedures are maintained in the project knowledge base. We maintain at least one backup resource with domain knowledge for each critical role, enabling seamless coverage during absences and transitions.

Retention: We recognize that resource continuity is highly valued in Government of Canada engagements and actively invest in retention. Our retention strategies include competitive compensation, professional development opportunities (certifications, training, conferences), clear career progression paths, and engagement in meaningful government projects.',
    ARRAY['541512', '541519', '561320'],
    ARRAY['PSPC', 'SSC', 'DND', 'CRA', 'ESDC', 'TBS']
);


-- =========================================================================
-- PAST PERFORMANCE (4 templates)
-- =========================================================================

INSERT INTO templates (title, category, content, naics_codes, department_tags) VALUES

-- 20. IT Infrastructure Project Narrative
(
    'IT Infrastructure Project Past Performance Narrative',
    'past_performance',
    'Project Title: [Project Title]
Client: [Department Name]
Contract Number: [Contract Number]
Contract Value: $[Value]
Period of Performance: [Start Date] to [End Date]
Reference Contact: [Name, Title, Email, Phone]

Project Description and Scope: [Company Name] was engaged to [describe the scope of the IT infrastructure project, e.g., design, deploy, and manage a new enterprise data centre infrastructure, migrate legacy workloads to a cloud-hosted environment, or modernize the departmental network infrastructure]. The project supported approximately [X] users across [X] locations, with systems classified at the [Protected A/B/C or Classified] level. The scope included [list key scope elements: hardware procurement and installation, network design and implementation, server virtualization, storage area network deployment, backup and disaster recovery, monitoring and alerting, operational documentation, and transition to steady-state operations].

Relevance to Current Requirement: This project is directly relevant to the current requirement because it demonstrates our experience in [list 3-5 specific areas of relevance, e.g., deploying enterprise infrastructure in a Government of Canada Protected B environment, managing complex hardware procurement through the GC procurement process, integrating with SSC-managed network and security infrastructure, achieving ITSG-33 SA&A for infrastructure systems, and providing bilingual project documentation and reporting].

Challenges and Solutions: [Describe 2-3 significant challenges encountered and how they were resolved. Examples: tight timeline driven by lease expiration of existing data centre space, requiring parallel execution of migration waves; integration complexity with legacy systems that lacked documentation; vendor supply chain delays requiring rapid re-planning and alternative sourcing; or security assessment findings that required architectural changes mid-project.]

Outcomes and Results: The project was delivered [on time / X weeks ahead of schedule] and [within budget / X% under budget]. Key outcomes included: [list quantifiable results, e.g., 99.99% uptime achieved during the first 12 months of operations, 40% reduction in infrastructure operating costs, 60% improvement in backup and recovery times, successful migration of X applications with zero data loss, and achievement of Authority to Operate within X weeks of deployment]. Client satisfaction was rated [X/5] in the post-project evaluation, and the contract was [extended/renewed/expanded in scope] based on our performance.',
    ARRAY['541512', '541513', '518210'],
    ARRAY['SSC', 'DND', 'CRA', 'PSPC']
),

-- 21. Software Development Project Narrative
(
    'Software Development Project Past Performance Narrative',
    'past_performance',
    'Project Title: [Project Title]
Client: [Department Name]
Contract Number: [Contract Number]
Contract Value: $[Value]
Period of Performance: [Start Date] to [End Date]
Reference Contact: [Name, Title, Email, Phone]

Project Description and Scope: [Company Name] was engaged to design, develop, and deploy a [describe the application type, e.g., web-based case management system, citizen-facing service portal, internal workflow automation platform, or data analytics dashboard] for [Department Name]. The application serves approximately [X] internal users and/or [X] external users (Canadian citizens and businesses), processes [X] transactions per [day/month/year], and manages [describe the nature and volume of data]. The project was delivered using Agile methodology (Scrum) with two-week sprints over a [X]-month delivery period.

Technical Environment: The application was developed using [list technology stack, e.g., React/Angular front-end, .NET Core/Java Spring Boot back-end, PostgreSQL/SQL Server database, deployed on Azure App Service/AWS ECS]. The solution integrates with [list key integrations, e.g., departmental identity provider (ADFS/Azure AD), GCNotify for citizen notifications, Canada Post address validation API, payment gateway]. The application is fully bilingual (English and French), meets WCAG 2.1 AA accessibility standards, and is designed following responsive web design principles.

Relevance to Current Requirement: This project demonstrates our proven capability in [list 3-5 areas of relevance, e.g., delivering complex web applications in a Government of Canada Protected B environment, implementing Agile delivery with GC governance requirements, achieving high user adoption through user-centred design and iterative feedback, integrating with GC common services and shared platforms, and building accessible and bilingual digital services that comply with GC Web Standards].

Challenges and Solutions: [Describe 2-3 significant challenges. Examples: evolving requirements driven by legislative changes during the development period, requiring rapid backlog reprioritization and sprint replanning; complex data migration from a 20-year-old legacy system with inconsistent data quality; achieving WCAG 2.1 AA compliance for a data-intensive application with complex interactive tables and charts; or coordinating releases with multiple departmental systems that have rigid change windows.]

Outcomes and Results: The project delivered [X] features across [X] releases over [X] months. [X]% of planned features were delivered within the original budget and schedule. Post-launch metrics demonstrate [list results, e.g., 94% user satisfaction rating, 70% reduction in manual processing time, 50% reduction in error rates compared to the legacy system, 99.9% application availability, and processing times reduced from X days to X hours]. The application now supports [X] active users and processes [X] transactions monthly.',
    ARRAY['541511', '541512'],
    ARRAY['ESDC', 'CRA', 'IRCC', 'HC', 'PSPC']
),

-- 22. Cybersecurity Assessment Project Narrative
(
    'Cybersecurity Assessment Project Past Performance Narrative',
    'past_performance',
    'Project Title: [Project Title]
Client: [Department Name]
Contract Number: [Contract Number]
Contract Value: $[Value]
Period of Performance: [Start Date] to [End Date]
Reference Contact: [Name, Title, Email, Phone]

Project Description and Scope: [Company Name] was engaged to conduct a comprehensive cybersecurity assessment of [Department Name]''s [describe scope, e.g., enterprise IT environment, cloud infrastructure, web application portfolio, or operational technology network]. The assessment encompassed [X] systems, [X] applications, and [X] network segments, covering both the unclassified and Protected B network environments. The scope of services included vulnerability assessment and penetration testing (infrastructure and web application), security architecture review, security policy and process review against ITSG-33 and CCCS guidelines, security awareness maturity evaluation, and incident response capability assessment.

Methodology: Our assessment followed a structured methodology aligned with ITSG-33, the OWASP Testing Guide, the PTES (Penetration Testing Execution Standard), and NIST SP 800-115 (Technical Guide to Information Security Testing and Assessment). All testing was conducted by security professionals holding OSCP, GIAC GPEN, CISSP, and CISM certifications, with active Secret-level security clearances. Testing was coordinated with the departmental IT Security team and conducted within agreed rules of engagement, testing windows, and escalation procedures.

Relevance to Current Requirement: This project demonstrates our expertise in [list 3-5 areas, e.g., conducting large-scale security assessments in Government of Canada environments, applying the ITSG-33 security control framework to evaluate compliance posture, identifying and communicating vulnerabilities to both technical and executive audiences, providing actionable remediation recommendations with prioritization and effort estimates, and working within the GC security governance framework including coordination with departmental CISOs and the GC Cyber Centre].

Key Findings and Impact: Our assessment identified [X] findings across Critical ([X]), High ([X]), Medium ([X]), and Low ([X]) severity levels. Critical and High findings included [describe categories without revealing specific vulnerabilities, e.g., outdated operating systems with known exploitable vulnerabilities, misconfigured cloud security controls that permitted unauthorized access, web application vulnerabilities enabling data exfiltration, and gaps in security monitoring that could allow persistent threat actor access]. We provided a prioritized Remediation Roadmap with 30-60-90 day action plans and worked with the departmental team through [X] follow-up assessment cycles to validate remediation effectiveness.

Outcomes: Following implementation of our recommendations, the department achieved a [X]% reduction in Critical and High vulnerabilities, successfully completed its ITSG-33 SA&A reassessment, improved its security monitoring detection rate by [X]%, and enhanced its incident response capability from a maturity level of [X] to [X] on the CCCS maturity model.',
    ARRAY['541512', '541519', '561621'],
    ARRAY['CSE', 'SSC', 'DND', 'RCMP', 'CBSA']
),

-- 23. Cloud Migration Project Narrative
(
    'Cloud Migration Project Past Performance Narrative',
    'past_performance',
    'Project Title: [Project Title]
Client: [Department Name]
Contract Number: [Contract Number]
Contract Value: $[Value]
Period of Performance: [Start Date] to [End Date]
Reference Contact: [Name, Title, Email, Phone]

Project Description and Scope: [Company Name] was engaged to plan and execute the migration of [Department Name]''s [describe scope, e.g., application portfolio of X applications, data centre workloads comprising X servers and X TB of data, or departmental collaboration platform] from [describe source environment, e.g., on-premises data centres, legacy hosting provider, or existing cloud tenant] to [describe target environment, e.g., Microsoft Azure Canada Central/East regions, AWS Canada (Central) region, or GC-managed cloud environment through SSC]. The migration was part of the department''s Cloud Adoption Strategy and aligned with the GC Cloud First policy.

Approach: We followed our structured migration methodology beginning with a Discovery and Assessment phase that inventoried all workloads using automated discovery tools, assessed cloud readiness, identified dependencies, estimated migration complexity, and categorized each workload using the 7Rs framework. Our Planning phase designed the target cloud architecture (landing zones, network topology, IAM, security controls) aligned with GC Cloud Guardrails and ITSG-33 PBMM requirements. Migration Execution proceeded in [X] waves over [X] months, with each wave following a rehearse-migrate-validate-cutover cycle with documented rollback procedures.

Relevance to Current Requirement: This project directly demonstrates our capability in [list areas, e.g., planning and executing large-scale cloud migrations for Government of Canada departments, designing cloud landing zones that comply with GC Cloud Guardrails and ITSG-33, migrating diverse workload types (VMs, databases, containers, web applications) using appropriate tools and techniques, managing the organizational change aspects of cloud adoption including training and operating model transformation, and optimizing cloud costs through right-sizing, reserved instances, and automated scaling].

Challenges and Solutions: [Describe challenges, e.g., several legacy applications had undocumented dependencies that were discovered during rehearsal migrations, requiring rapid architecture adjustments; network bandwidth constraints between on-premises and cloud environments necessitated a hybrid migration approach using offline data transfer for large datasets; achieving ITSG-33 SA&A for the cloud environment required close collaboration with the departmental CISO and SSC to navigate the shared responsibility model; or legacy applications required refactoring to function correctly in the cloud due to hardcoded IP addresses, local file system dependencies, and assumptions about network latency.]

Outcomes: The migration was completed [on time/ahead of schedule] and [within/under budget]. Key outcomes included: [X] applications successfully migrated with zero data loss and [X] hours of total downtime (planned); [X]% reduction in infrastructure operating costs (from $[X]/month to $[X]/month); [X]% improvement in application availability (from [X]% to [X]%); [X]% reduction in time-to-provision new infrastructure (from [X] weeks to [X] hours); achievement of ITSG-33 Authority to Operate for the cloud environment; and retirement of [X] on-premises servers, reducing the department''s physical data centre footprint by [X]%.',
    ARRAY['541512', '518210', '541519'],
    ARRAY['SSC', 'DND', 'CRA', 'ESDC', 'PSPC']
);


-- =========================================================================
-- PRICING (4 templates)
-- =========================================================================

INSERT INTO templates (title, category, content, naics_codes, department_tags) VALUES

-- 24. Time & Materials Pricing Rationale
(
    'Time and Materials Pricing Rationale',
    'pricing',
    'Our Time and Materials (T&M) pricing model is proposed for this engagement based on the nature of the requirement, which involves [describe rationale, e.g., ongoing advisory services where the scope evolves based on emerging priorities, specialized technical resources embedded within departmental teams, or work streams where requirements are iteratively defined through Agile delivery]. The T&M model provides [Department Name] with maximum flexibility to direct resources toward the highest-priority activities while ensuring value for money through transparent rate structures and robust utilization tracking.

Rate Structure: Our per diem rates are established for each resource category defined in the Statement of Work, reflecting the seniority level, technical specialization, and security clearance requirements of each category. Rates are fully burdened and include all costs associated with providing the resource, including salary, benefits, overhead (office space, equipment, software licences, insurance, corporate support services), and profit margin. There are no additional charges for travel within the National Capital Region, administrative support, or management oversight.

The following factors are considered in establishing our rates for each resource category: market compensation data for the specific skill set and experience level (sourced from industry salary surveys including Robert Half, Hays, and TBS Proactive Disclosure data); the premium associated with maintaining active Government of Canada security clearances; the cost of maintaining technical currency through ongoing professional development and certification maintenance; our corporate overhead rate (which we continuously work to minimize through operational efficiency); and a fair and reasonable profit margin that sustains our business while delivering value to the Crown.

Rate Competitiveness: We have benchmarked our proposed rates against publicly available pricing from comparable Government of Canada contracts (sourced from Buyandsell.gc.ca and Proactive Disclosure databases) and confirm that our rates are competitive within the market range for each resource category. Where our rates may appear above the median, this reflects the quality differential of our resources — measured by years of relevant GC experience, depth of technical expertise, and track record of delivering results — which translates to higher productivity and lower total cost of ownership.

Cost Controls: To ensure that the T&M model delivers value for money, we implement the following cost control mechanisms: detailed monthly timesheets approved by the departmental Task Authority; weekly utilization reports showing hours worked by resource, task, and work stream; monthly financial reports comparing actual expenditures against budget forecasts; quarterly efficiency reviews that evaluate whether resource allocation is optimized; and a cap on total contract expenditure with 75% and 90% budget consumption alerts to the Contracting Authority.

Travel and Expenses: Travel and living expenses, when required for work outside the National Capital Region, are claimed at cost in accordance with the National Joint Council Travel Directive rates. Travel requires prior written authorization from the Technical Authority. We do not apply markup or administrative fees to travel expenses.',
    ARRAY['541512', '541511', '541519'],
    ARRAY['PSPC', 'SSC', 'TBS', 'DND', 'CRA']
),

-- 25. Firm Fixed Price Rationale
(
    'Firm Fixed Price Rationale',
    'pricing',
    'Our Firm Fixed Price (FFP) proposal provides [Department Name] with cost certainty for the delivery of the defined scope of work. Under this pricing model, [Company Name] assumes the financial risk associated with delivering the specified deliverables within the quoted price, regardless of the actual effort required. This model is appropriate for this requirement because the scope of work is well-defined, the deliverables are clearly specified, and acceptance criteria are objective and measurable.

Pricing Methodology: Our FFP is derived from a detailed bottom-up cost estimate based on the Work Breakdown Structure (WBS) developed during our proposal preparation. For each work package, we estimated the effort (in person-days) required by resource category, applied our standard per diem rates, and added risk contingency based on our assessment of technical complexity, schedule risk, and scope uncertainty. The total price represents our best estimate of the cost to deliver, including a contingency provision and a fair profit margin.

The pricing components are as follows:
- Direct Labour: Estimated effort for each phase and work package, by resource category, at our standard rates. Effort estimates are based on our experience delivering comparable projects for Government of Canada departments, calibrated by the specific complexity factors of this engagement.
- Direct Non-Labour Costs: Software licences, cloud infrastructure costs (for development and testing environments), specialized tools, and third-party services required for delivery. These are itemized and estimated based on vendor quotes or historical cost data.
- Risk Contingency: A provision for identified risks that may require additional effort or resources to manage. The contingency amount is proportional to the assessed risk level and is managed transparently through our risk management process.
- Corporate Overhead and Profit: Applied as a percentage of direct costs, covering our corporate support functions, facilities, insurance, and a fair return on investment.

Milestone-Based Payments: We propose a milestone-based payment schedule aligned with the delivery of key project milestones and acceptance of associated deliverables. Payments are triggered by the departmental acceptance of specified deliverables, providing assurance that payment is tied to demonstrated progress. A typical milestone payment schedule for a project of this nature would be: 15% upon approval of the Project Management Plan and Solution Design; 20% upon completion of the Development phase (sprint deliverables accepted); 20% upon completion of System Integration Testing; 15% upon completion of User Acceptance Testing; 20% upon Go-Live and operational acceptance; and 10% upon completion of the Warranty/Stabilization period.

Change Management: Any changes to the defined scope of work will be managed through the formal Change Control Process described in our Management Approach. Change requests that impact the FFP will be estimated, documented, and submitted for approval by the Contracting Authority before work proceeds. Approved changes result in a contract amendment adjusting the FFP accordingly.',
    ARRAY['541512', '541511', '541519'],
    ARRAY['PSPC', 'SSC', 'DND', 'CRA']
),

-- 26. Task-Based Pricing Rationale
(
    'Task-Based Pricing Rationale',
    'pricing',
    'Our Task-Based Pricing model combines the cost predictability of firm fixed pricing with the flexibility of a time-and-materials arrangement, making it well-suited for engagements where the overall scope encompasses multiple discrete work streams that are defined and authorized incrementally. Under this model, individual Task Authorizations (TAs) are issued by the Technical Authority as specific work requirements are identified, each with a defined scope, deliverables, timeline, and firm fixed price or ceiling price.

Task Authorization Process: When [Department Name] identifies a work requirement, the Technical Authority issues a Task Authorization Request (TAR) describing the requirement, desired deliverables, timeline, and any constraints. [Company Name] responds with a Task Authorization Proposal (TAP) within [X] business days, providing a detailed work plan, resource assignment, schedule, and price estimate (firm fixed price for well-defined tasks, or ceiling price for tasks with inherent scope uncertainty). The Technical Authority reviews, negotiates if necessary, and authorizes the task by signing the Task Authorization. Work commences only upon receipt of signed authorization.

Pricing Approach for Individual Tasks: Each Task Authorization is priced based on a bottom-up effort estimate using the approved rate schedule established in the contract. The pricing process involves decomposing the task into work packages, estimating effort by resource category based on complexity assessment and historical data from similar tasks, applying the approved per diem rates, adding task-specific non-labour costs (if any), and incorporating an appropriate risk provision based on the assessed complexity and uncertainty.

For tasks priced on a firm fixed price basis, the price represents our commitment to deliver the specified deliverables regardless of actual effort. For tasks priced on a ceiling price basis (used when some scope uncertainty exists), we commit that the total cost will not exceed the authorized ceiling, and any unused budget is returned to the contract. Actual costs are tracked and reported transparently, with invoicing based on progress milestones or monthly effort reporting as specified in each TA.

Volume and Efficiency Considerations: As the engagement progresses and we gain deeper familiarity with departmental systems, processes, and standards, we expect to achieve efficiency improvements that benefit the Crown. Our pricing for subsequent tasks reflects this learning curve, with effort estimates calibrated based on actual performance data from completed tasks. We provide quarterly efficiency reports that track trends in effort-per-deliverable and identify opportunities for further optimization.

Financial Management and Reporting: We provide comprehensive financial reporting at both the individual Task Authorization level and the overall contract level. Monthly reports include actual expenditures by task, budget consumption and forecast, resource utilization, and remaining contract capacity. This transparency enables the Technical Authority to make informed decisions about task prioritization, resource allocation, and budget planning.',
    ARRAY['541512', '541511', '541519'],
    ARRAY['PSPC', 'SSC', 'TBS', 'DND', 'CRA', 'ESDC']
),

-- 27. Blended Rate Pricing Rationale
(
    'Blended Rate Pricing Rationale',
    'pricing',
    'Our Blended Rate pricing model offers [Department Name] a simplified, predictable pricing structure that reflects the anticipated mix of resource categories required to deliver the services under this contract. Rather than quoting individual rates for each of the [X] resource categories defined in the Statement of Work, we propose a single blended per diem rate that accounts for the expected utilization proportion of each resource category based on our experience delivering comparable services to Government of Canada departments.

Blended Rate Derivation: Our proposed blended rate of $[X] per person-day is calculated as the weighted average of our individual resource category rates, with weights reflecting the anticipated resource mix for a typical engagement of this nature. The derivation is as follows:

[Resource Category 1, e.g., Senior Consultant/Architect]: [X]% of total effort at $[X]/day
[Resource Category 2, e.g., Intermediate Developer/Analyst]: [X]% of total effort at $[X]/day
[Resource Category 3, e.g., Junior Developer/Tester]: [X]% of total effort at $[X]/day
[Resource Category 4, e.g., Project Manager]: [X]% of total effort at $[X]/day

Weighted Average (Blended Rate): $[X] per person-day

This blended rate is fully burdened and includes all costs associated with providing resources, including compensation, benefits, overhead, tools and technology, professional development, and profit margin. There are no additional charges for management oversight, quality assurance, administrative support, or travel within the National Capital Region.

Advantages of the Blended Rate Model: The blended rate model offers several advantages for this type of engagement. Simplified administration reduces the overhead associated with tracking and invoicing at the individual rate category level. Budget predictability enables straightforward forecasting of monthly and annual costs based on the number of resource-days authorized. Flexibility allows the contractor to optimize the resource mix for each task without requiring contract amendments — deploying senior resources for complex architecture decisions and junior resources for routine implementation tasks, while the client pays the same rate. This encourages efficiency, as the contractor is incentivized to use the most cost-effective resource for each activity.

Cost Protection Mechanisms: To ensure that the blended rate model delivers value for money, we commit to maintaining a minimum ratio of senior resources (defined as resources meeting the Level 2 and Level 3 experience requirements in the SOW) at no less than [X]% of total effort. Monthly resource utilization reports will disclose the actual resource mix by category, enabling the Technical Authority to verify that the resource composition is appropriate for the work being performed.

Rate Stability: We propose that the blended rate remain fixed for the initial contract period of [X] years. For option periods, rate adjustments will be limited to the annual increase in the Consumer Price Index for Canada (All Items) as published by Statistics Canada, ensuring that rate growth is tied to an objective, transparent economic indicator.',
    ARRAY['541512', '541511', '541519'],
    ARRAY['PSPC', 'SSC', 'TBS', 'CRA', 'ESDC']
);


-- =========================================================================
-- COMPLIANCE (5 templates)
-- =========================================================================

INSERT INTO templates (title, category, content, naics_codes, department_tags) VALUES

-- 28. Security Clearance Compliance
(
    'Security Clearance Compliance',
    'other',
    '[Company Name] confirms its ability to comply with all personnel security requirements specified in the Statement of Work and the Security Requirements Check List (SRCL). We have extensive experience managing security clearance requirements for Government of Canada engagements and maintain a dedicated Security Officer responsible for clearance processing, maintenance, and compliance.

Current Clearance Inventory: [Company Name] currently maintains [X] personnel with active Government of Canada security clearances, distributed as follows:
- Top Secret: [X] personnel
- Secret: [X] personnel
- Reliability Status: [X] personnel

All proposed key personnel identified in our proposal hold the required clearance level or higher, as detailed in the resource matrix. Personnel security clearances are maintained through the Contract Security Program administered by PSPC, and our organization holds a valid Facility Security Clearance at the [Secret/Top Secret] level, Organization Security Clearance number [X].

Clearance Processing: For situations where additional resources require new or upgraded clearances, we have established efficient processes to initiate clearance requests promptly. Our average processing timeline for Reliability Status is [X] weeks, for Secret clearance is [X] weeks, and for Top Secret clearance is [X] weeks (subject to PSPC processing times, which are beyond our control). We submit complete, accurate clearance packages to minimize processing delays, and our Security Officer maintains regular communication with the PSPC Industrial Security Program to track clearance status.

Compliance with Security Requirements: We commit to full compliance with the security requirements specified in the SRCL, including but not limited to: ensuring that all personnel accessing departmental facilities, systems, or information hold the required level of security clearance before commencing work; reporting any security incidents, changes in personnel circumstances, or clearance status changes to the departmental security authority promptly; complying with all departmental security policies, procedures, and directives including those governing the handling, storage, and transmission of classified and protected information; ensuring that personnel complete any required security awareness or briefing sessions before accessing sensitive environments; and cooperating fully with any security investigations or audits conducted by the departmental security authority or PSPC.

Facility Security: Our Ottawa office at [address] is equipped with a secure work area that meets the physical security requirements for handling Protected B information, including access control (card reader and PIN), alarm system monitored 24/7, approved document storage (Class B security containers), secure disposal (crosscut shredding), and visitor management procedures. For work requiring access to classified information at the Secret or Top Secret level, our personnel work exclusively within departmental secure facilities.',
    ARRAY['541512', '541519', '561621'],
    ARRAY['PSPC', 'DND', 'CSE', 'RCMP', 'CSIS', 'CBSA', 'SSC']
),

-- 29. Official Languages Compliance
(
    'Official Languages Compliance',
    'other',
    '[Company Name] is committed to full compliance with the Official Languages Act, the Official Languages (Communications with and Services to the Public) Regulations, and the Standard on Official Languages for Communications and Services. We recognize the fundamental importance of linguistic duality in the Government of Canada and ensure that our service delivery respects and supports the language rights of all Canadians and federal employees.

Bilingual Service Delivery: All services delivered under this contract are available in both English and French. Our team includes bilingual professionals capable of working, communicating, and delivering in both official languages. For this engagement, we propose [X] bilingual resources (CBC/CBC or equivalent proficiency), ensuring that the client team and end users receive service in the official language of their choice at all times.

Bilingual Deliverables: All written deliverables produced under this contract — including reports, documentation, training materials, user guides, and communications — are delivered simultaneously in both English and French. We do not produce deliverables in one language first and then translate; rather, we develop content in a bilingual-by-design approach where bilingual team members draft content considering both linguistic versions from the outset. Where translation is required (for highly technical content or large-volume documentation), we engage certified translators who are members of the Ordre des traducteurs, terminologistes et interprètes agréés du Québec (OTTIAQ) or equivalent professional body, with subject-matter expertise in the relevant domain.

Software and Application Development: For software development projects, our bilingual-by-design approach ensures that both official language versions are developed, tested, and deployed concurrently. Our development practices include: externalization of all user-facing text strings into resource files for both English and French; bilingual user interface design that accounts for text expansion (French text is typically 15-20% longer than English); bilingual content management for dynamic content; bilingual error messages, notifications, and system communications; user language preference detection and persistence; and bilingual accessibility features (alt text, ARIA labels, screen reader content).

Quality Assurance for Linguistic Quality: Our quality assurance process includes dedicated linguistic review by qualified bilingual reviewers for all user-facing content. Automated tools verify that both language versions are complete and synchronized (no untranslated strings). User acceptance testing is conducted in both official languages by native speakers to verify natural, idiomatic expression in both versions.

Official Languages in Project Management: Project management activities including meetings, status reports, and stakeholder communications are conducted in the official language preferred by each participant. Meeting agendas and minutes are produced in both official languages. Our Project Manager is bilingual (CBC/CBC or equivalent) and comfortable conducting business in both English and French.',
    ARRAY['541512', '541511', '541519', '541930'],
    ARRAY['PSPC', 'TBS', 'PCH', 'SSC', 'CRA', 'ESDC']
),

-- 30. Accessibility Compliance (WCAG/CAN-ASC)
(
    'Accessibility Compliance — WCAG and Accessible Canada Act',
    'other',
    '[Company Name] is committed to designing and delivering solutions that are accessible to all users, including persons with disabilities. Our accessibility approach complies with the Accessible Canada Act, the Standard on Web Accessibility (which requires WCAG 2.1 Level AA conformance for GC web content), the CAN/ASC-EN 301 549 standard for ICT accessibility, and the Policy on Communications and Federal Identity.

Accessibility by Design: Accessibility is not an afterthought in our development process — it is a foundational design principle embedded from the earliest stages. Our UX designers are trained in inclusive design practices and create wireframes and prototypes that consider the full range of user abilities, including visual, auditory, motor, and cognitive disabilities. Design reviews include accessibility checkpoints that evaluate colour contrast (minimum 4.5:1 for normal text, 3:1 for large text), touch target sizes (minimum 44x44 CSS pixels), keyboard navigability, focus management, and content structure.

Technical Implementation: Our development team implements accessibility using semantic HTML, WAI-ARIA (Accessible Rich Internet Applications) landmarks, roles, states, and properties, and follows the ARIA Authoring Practices Guide for interactive components. Specific implementation practices include: proper heading hierarchy (H1-H6) for document structure; meaningful link text and button labels; alternative text for all informative images; captions and transcripts for audio and video content; skip navigation links; visible focus indicators; support for browser zoom up to 200% without loss of content or functionality; responsive design that adapts to user-defined text sizes; avoidance of content that flashes more than three times per second; and form inputs with visible labels, instructions, and error messages.

Assistive Technology Testing: We test all deliverables with the assistive technologies most commonly used by Government of Canada employees and Canadian citizens. Our testing matrix includes screen readers (JAWS, NVDA on Windows; VoiceOver on macOS and iOS; TalkBack on Android), screen magnification (ZoomText, Windows Magnifier), voice control (Dragon NaturallySpeaking), and keyboard-only navigation. We also test with high contrast mode, reduced motion preferences, and custom colour schemes.

Accessibility Testing Process: Our testing process includes three layers. Automated scanning using axe-core (integrated into our CI/CD pipeline) and the WAVE tool identifies programmatic accessibility issues such as missing alt text, insufficient colour contrast, and improper ARIA usage. Manual expert review by certified accessibility specialists (IAAP CPWA or CPACC certified) evaluates aspects that automated tools cannot assess, including reading order, keyboard interaction patterns, and meaningful sequence. User testing with persons with disabilities validates the actual usability of the solution with real users of assistive technologies.

Accessibility Documentation: We provide an Accessibility Conformance Report (ACR) based on the Voluntary Product Accessibility Template (VPAT) format for all delivered solutions, documenting conformance with each WCAG 2.1 Level AA success criterion. Known limitations are documented with remediation plans and timelines.',
    ARRAY['541511', '541512', '541519'],
    ARRAY['PSPC', 'TBS', 'SSC', 'ESDC', 'CRA', 'HC']
),

-- 31. Indigenous Procurement Compliance
(
    'Indigenous Procurement Compliance — PSIB and IIPC',
    'other',
    '[Company Name] is a certified Indigenous-owned business and is committed to supporting the Government of Canada''s Indigenous procurement objectives, including the Procurement Strategy for Indigenous Business (PSIB), the Indigenous and Inclusive Procurement Commitment (IIPC), and the target of awarding a minimum of 5% of federal contract value to Indigenous businesses as outlined in the mandate commitment.

Indigenous Business Certification: [Company Name] is registered in the Indigenous Business Directory maintained by Indigenous Services Canada and meets the eligibility criteria for the Procurement Strategy for Indigenous Business. Our company is [majority/wholly] owned and controlled by [Indigenous person(s)/community]. We maintain current registration and can provide certification documentation upon request.

Indigenous Employment and Subcontracting: For this engagement, we commit to the following Indigenous participation targets: a minimum of [X]% of the total contract value will be performed by Indigenous employees or Indigenous subcontractors; a minimum of [X] Indigenous full-time equivalent (FTE) positions will be maintained throughout the contract period; and we will actively recruit Indigenous candidates for all open positions related to this contract, including participation in Indigenous job fairs, partnerships with Indigenous training institutions, and postings on Indigenous employment platforms.

Indigenous Community Benefits: Beyond direct employment, [Company Name] contributes to Indigenous economic reconciliation through several initiatives: our Indigenous Internship Program provides paid internship opportunities for Indigenous post-secondary students in STEM disciplines, with [X] interns hosted annually; our scholarship program provides [X] scholarships per year to Indigenous students pursuing technology-related education; we partner with Indigenous training organizations to provide IT skills development programs in Indigenous communities; and a minimum of [X]% of our annual procurement spend is directed to Indigenous-owned suppliers and subcontractors.

Capacity Building: As part of our delivery model, we invest in building Indigenous capacity in the technology sector. For this engagement, we will implement a mentorship program pairing Indigenous junior resources with senior technical leaders, provide access to professional development and certification training (with [X] certifications funded annually for Indigenous team members), create career development plans for Indigenous employees that provide clear pathways to senior technical and management roles, and report quarterly on Indigenous employment, training, and capacity building outcomes.

Reporting: We provide quarterly Indigenous Participation Reports to the Contracting Authority documenting the percentage of contract value performed by Indigenous employees and subcontractors, the number of Indigenous FTEs, training and professional development activities, community benefit initiatives, and progress against participation targets. We are committed to transparency in reporting and welcome audits of our Indigenous participation claims.',
    ARRAY['541512', '541511', '541519'],
    ARRAY['PSPC', 'ISC', 'CIRNAC', 'SSC', 'TBS']
),

-- 32. Environmental Sustainability Compliance
(
    'Environmental Sustainability Compliance',
    'other',
    '[Company Name] is committed to minimizing the environmental impact of our operations and service delivery, aligned with the Federal Sustainable Development Strategy, the Policy on Green Procurement, the Greening Government Strategy, and the Government of Canada''s commitment to achieving net-zero emissions by 2050.

Green IT Practices: Our approach to environmentally sustainable IT service delivery encompasses the full lifecycle of technology solutions. In solution design, we prioritize cloud-native architectures that leverage the energy efficiency of hyperscale data centres (which are significantly more energy-efficient per workload than on-premises facilities). We design applications for resource efficiency — optimizing code performance, implementing auto-scaling to avoid over-provisioning, and selecting appropriate compute tiers to minimize idle resource consumption.

Cloud Sustainability: When deploying solutions on cloud platforms, we leverage provider sustainability tools (Microsoft Emissions Impact Dashboard, AWS Customer Carbon Footprint Tool) to measure and report the carbon footprint of our cloud workloads. We select Canadian cloud regions powered by clean energy sources where available and configure workloads to optimize for carbon efficiency in addition to cost and performance.

Electronic Waste Reduction: For engagements involving hardware, we implement responsible lifecycle management practices including procurement of EPEAT-registered equipment, maximizing equipment lifespan through proper maintenance and timely upgrades, and end-of-life disposal through certified e-waste recyclers (R2 or e-Stewards certified) that ensure responsible handling of hazardous materials and maximize material recovery.

Remote and Hybrid Work: Our service delivery model embraces remote and hybrid work arrangements, reducing the environmental impact of daily commuting. For this engagement, we propose a hybrid delivery model with [X]% of work performed remotely, reducing transportation emissions while maintaining effective collaboration with the departmental team. When on-site presence is required, we encourage the use of public transit and provide transit subsidies to our employees.

Paper Reduction: We operate a digital-first document management approach, minimizing paper usage throughout our operations. All project documentation, reports, and deliverables are produced and managed electronically. When printing is necessary, we use recycled paper and default to double-sided printing. Our internal operations target a year-over-year reduction in paper consumption.

Environmental Reporting: We track and report on environmental metrics including cloud workload carbon footprint, electronic waste diverted from landfill, paper consumption, and employee commuting emissions. These metrics are available for inclusion in departmental sustainable development reporting as required.

Continuous Improvement: We review our environmental practices annually and set improvement targets aligned with the Government of Canada''s Greening Government commitments. We actively participate in industry sustainability initiatives and apply emerging best practices in green IT to our operations and client engagements.',
    ARRAY['541512', '541519', '541620'],
    ARRAY['PSPC', 'TBS', 'ECCC', 'NRCAN', 'SSC']
);


-- =========================================================================
-- TRANSITION & CLOSEOUT (4 templates)
-- =========================================================================

INSERT INTO templates (title, category, content, naics_codes, department_tags) VALUES

-- 33. Transition-In Plan
(
    'Transition-In Plan',
    'transition_plan',
    'Our Transition-In Plan describes the structured approach for onboarding [Company Name] as the service provider and establishing full operational capability within the timeframe specified in the contract. We recognize that a well-executed transition-in is critical to minimizing service disruption and establishing the foundation for successful long-term service delivery.

Transition-In Phases: Our transition-in follows a three-phase approach over [X] weeks:

Phase 1 — Mobilization (Weeks 1-2): During mobilization, we finalize the assignment of key personnel, initiate security clearance processing for any resources requiring new or upgraded clearances, establish project governance structures (Steering Committee, Working Groups), negotiate and sign teaming agreements with subcontractors, set up project management tools and collaboration platforms, and conduct an initial kick-off meeting with departmental stakeholders. The Project Manager, Client Relationship Manager, and key technical leads are assigned immediately upon contract award and begin engagement with the departmental team.

Phase 2 — Knowledge Acquisition (Weeks 3-6): During this phase, our team conducts intensive knowledge acquisition activities. We review all available documentation including architecture diagrams, operational procedures, known issue logs, and service level reports. We conduct structured knowledge transfer sessions with the incumbent contractor and/or departmental staff covering application architecture and codebase, infrastructure configurations and dependencies, operational procedures and runbooks, known issues and workarounds, stakeholder landscape and communication preferences, and service level history and performance trends. Our technical team gains hands-on access to development, staging, and production environments (under supervision initially) to build familiarity with the technology stack and operational tooling.

Phase 3 — Parallel Operations and Assumption of Responsibility (Weeks 7-X): During parallel operations, our team progressively assumes operational responsibilities while the incumbent remains available for support. We begin with low-risk activities (monitoring, documentation updates, minor enhancements) and progressively take on higher-risk responsibilities (production deployments, incident response, major change implementations) as demonstrated capability increases. Each responsibility transfer is validated through a readiness checklist and approved by the Technical Authority before the handover is considered complete.

Risk Mitigation: Transition-in carries inherent risks that we proactively manage. Key risks include incomplete knowledge transfer from the incumbent, delays in security clearance processing, and gaps in documentation. Our mitigation strategies include early engagement with the incumbent to negotiate knowledge transfer cooperation, proactive clearance processing initiated before contract award where possible, and reverse-engineering documentation for undocumented systems using automated discovery tools and codebase analysis.

Transition-In Deliverables: Upon completion of the transition-in phase, we deliver a Transition-In Completion Report documenting all knowledge acquired, gaps identified, remediation plans, updated operational procedures, and confirmation of readiness to assume full operational responsibility.',
    ARRAY['541512', '541513', '541519'],
    ARRAY['PSPC', 'SSC', 'DND', 'CRA', 'ESDC']
),

-- 34. Knowledge Transfer Plan
(
    'Knowledge Transfer Plan',
    'transition_plan',
    'Our Knowledge Transfer Plan ensures that critical knowledge is systematically captured, documented, and transferred to departmental staff and/or successor contractors throughout the engagement and at project closeout. Effective knowledge transfer mitigates key-person risk, builds departmental capacity, and ensures long-term sustainability of delivered solutions.

Knowledge Transfer Principles: Our approach to knowledge transfer is guided by four principles. Continuous over episodic — knowledge transfer is an ongoing activity throughout the engagement, not a last-minute exercise at contract end. Structured over ad-hoc — knowledge transfer activities follow a defined plan with clear objectives, schedules, and validation criteria. Multi-modal — different types of knowledge require different transfer mechanisms (documentation, mentoring, pair programming, workshops, recorded walkthroughs). Validated — knowledge transfer is considered complete only when the recipient demonstrates the ability to apply the knowledge independently.

Knowledge Domains: We organize knowledge into four domains, each with tailored transfer approaches:

Technical Knowledge includes architecture designs, code repositories, configuration details, integration specifications, and troubleshooting procedures. Transfer mechanisms include comprehensive technical documentation, architecture decision records (ADRs), annotated code repositories with README files and inline documentation, recorded technical walkthroughs, and pair programming sessions.

Operational Knowledge includes monitoring procedures, incident response playbooks, deployment runbooks, backup and recovery procedures, and performance tuning guidelines. Transfer mechanisms include documented Standard Operating Procedures (SOPs), runbook walkthroughs with hands-on practice, shadowing during production operations, and simulated incident response exercises.

Process Knowledge includes project management processes, quality assurance procedures, reporting templates, and governance workflows. Transfer mechanisms include process documentation, template libraries, and facilitated walk-throughs of each process with the departmental team.

Domain/Business Knowledge includes understanding of the business context, stakeholder landscape, regulatory environment, user needs, and organizational dynamics. Transfer mechanisms include documented stakeholder maps, business context briefings, user persona documentation, and facilitated introductions.

Knowledge Transfer Schedule: We develop a Knowledge Transfer Schedule that maps each knowledge item to a transfer mechanism, responsible party, recipient, target date, and validation method. For end-of-contract transitions, we begin structured knowledge transfer activities a minimum of [X] months before contract end, with increasing intensity in the final [X] months.

Validation and Acceptance: Each knowledge transfer item is validated through one or more of the following methods: the recipient successfully performs the task independently while observed by the transferor; the recipient passes a knowledge assessment (written or verbal); the recipient leads a walkthrough of the transferred domain for other team members; or the recipient handles a simulated scenario (e.g., incident, deployment) without assistance. Knowledge transfer is formally accepted by the Technical Authority based on validation evidence.',
    ARRAY['541512', '541511', '541519', '611430'],
    ARRAY['PSPC', 'SSC', 'TBS', 'DND', 'CRA']
),

-- 35. Transition-Out Plan
(
    'Transition-Out Plan',
    'transition_plan',
    'Our Transition-Out Plan describes the structured approach for transferring all services, knowledge, assets, and responsibilities to [Department Name] or a successor contractor at the conclusion of the contract. We are committed to ensuring a seamless transition that maintains service continuity and protects the Crown''s investment in the solutions and knowledge developed during the engagement.

Transition-Out Trigger and Timeline: Transition-out activities are initiated [X] months before the planned contract end date, or upon notification by the Contracting Authority that the contract will not be renewed or extended. The transition-out period is structured in three phases: Planning (4 weeks), Execution (8-12 weeks), and Validation and Closeout (4 weeks). Actual timelines are adjusted based on the complexity and scope of services being transitioned.

Transition-Out Planning: During the Planning phase, we work with the Technical Authority to develop a detailed Transition-Out Plan that identifies all services, systems, and responsibilities to be transitioned; defines the transition approach for each item (transfer to departmental staff, transfer to successor contractor, or decommission); establishes the transition schedule with milestones and dependencies; identifies resource requirements for both the outgoing and incoming teams; defines service level commitments during the transition period; and establishes risk mitigation strategies for the transition.

Knowledge Transfer: Comprehensive knowledge transfer is the cornerstone of our transition-out approach (see our Knowledge Transfer Plan for detailed methodology). During transition-out, we conduct structured knowledge transfer sessions covering all technical, operational, process, and business domain knowledge. We update all documentation to reflect the current state of systems and processes, including architecture diagrams, operational runbooks, configuration documentation, and troubleshooting guides. All knowledge transfer is validated through hands-on demonstrations by the receiving team.

Asset Transfer: We compile a complete inventory of all assets developed or maintained during the engagement and transfer them to the Crown. Assets include source code (in version control repositories with full commit history), documentation (in the departmental document management system), configuration files and Infrastructure-as-Code templates, test suites and test data, monitoring dashboards and alerting configurations, certificates and credentials (transferred securely to departmental administrators), and licences and subscriptions (transferred or terminated as appropriate).

Data and Access Management: We ensure the secure transfer of all data and the orderly revocation of access. All data in our possession is returned to the department or securely destroyed in accordance with the contract security requirements. Access credentials for all our personnel are revoked upon completion of their transition-out responsibilities. We provide written certification that all departmental data has been returned and that no copies are retained.

Cooperation Commitment: We commit to full cooperation during the transition-out period, including making our personnel available for knowledge transfer sessions, providing responsive support to the incoming team''s questions, and maintaining service levels throughout the transition. Our goal is to leave the department in a stronger position than when we started, with comprehensive documentation, well-maintained systems, and a trained team ready to sustain operations independently.',
    ARRAY['541512', '541513', '541519'],
    ARRAY['PSPC', 'SSC', 'DND', 'CRA', 'ESDC']
),

-- 36. Project Closeout Procedure
(
    'Project Closeout Procedure',
    'transition_plan',
    'Our Project Closeout Procedure ensures that all project activities are formally concluded, deliverables are accepted, lessons are captured, and administrative closure is completed in an orderly manner. This procedure aligns with PMBOK project closure best practices and Government of Canada project management policies.

Closeout Checklist: Our closeout process follows a comprehensive checklist organized into five categories:

Deliverable Acceptance: Verify that all contractual deliverables have been submitted and formally accepted by the Technical Authority. Compile a Deliverable Register documenting each deliverable, submission date, acceptance date, and any conditions or caveats noted during acceptance. Resolve any outstanding acceptance items or deficiencies. Obtain signed acceptance certificates for all major deliverables.

Financial Closure: Prepare a final financial reconciliation comparing actual expenditures against the contract value and individual task authorizations. Process all outstanding invoices and ensure all payments have been received. Reconcile any advance payments or holdbacks. Document any unexpended contract funds. Prepare final financial reports as required by the contract.

Knowledge Transfer and Documentation: Verify that all knowledge transfer activities defined in the Knowledge Transfer Plan have been completed and validated. Confirm that all project documentation is current, complete, and stored in the departmental document management system. Transfer ownership of all project management artifacts (project plans, risk registers, issue logs, decision logs, change logs) to the departmental project authority.

Administrative Closure: Return all departmental assets (laptops, access cards, tokens, keys) in our possession. Revoke access to all departmental systems, facilities, and networks for all project personnel. Update the departmental asset inventory to reflect returned items. Close out any project-specific procurement instruments (subcontracts, licences, subscriptions). Archive project records in accordance with the departmental retention schedule.

Lessons Learned and Performance Evaluation: Conduct a comprehensive Lessons Learned session with all project stakeholders, documenting what went well, what could be improved, and specific recommendations for future projects. Compile the Lessons Learned Report and submit it to the departmental project management community of practice. Participate in the Vendor Performance Evaluation process, providing any supporting documentation requested. Conduct an internal project retrospective to capture lessons for [Company Name]''s continuous improvement program.

Closeout Report: We prepare a Project Closeout Report that provides a comprehensive summary of the project including original objectives versus actual outcomes, scope delivered versus planned, schedule performance (planned versus actual milestones), financial performance (budget versus actual), quality metrics, risk management summary, key achievements and innovations, and recommendations for future phases or related initiatives. The Closeout Report is submitted to the Technical Authority and Contracting Authority for review and acceptance.

Warranty Period: Following formal project closure, we provide a warranty period of [X] months during which we address any defects in delivered work products at no additional cost to the Crown. The warranty covers functional defects (features not performing as specified in accepted deliverables), but does not cover new requirements, enhancements, or issues arising from changes made by others after acceptance.',
    ARRAY['541512', '541511', '541519'],
    ARRAY['PSPC', 'SSC', 'TBS', 'DND', 'CRA']
);


-- =========================================================================
-- STAFFING (4 templates)
-- =========================================================================

INSERT INTO templates (title, category, content, naics_codes, department_tags) VALUES

-- 37. Resource Matrix Template
(
    'Resource Matrix and Allocation Plan',
    'staffing',
    'The following Resource Matrix identifies the personnel proposed for this engagement, their qualifications, roles, security clearance status, and allocation. Our resource selection process prioritizes Government of Canada experience, technical depth, security clearance currency, and bilingual capability to ensure that the team delivers immediate value from day one.

Resource Allocation Model: Our resource allocation for this engagement follows a tiered model designed to optimize both quality and cost-effectiveness:

Tier 1 — Leadership and Architecture (approximately 15-20% of total effort): This tier includes the Project Manager, Solution Architect, and subject matter experts who provide strategic direction, technical leadership, and quality oversight. These resources are assigned on a fractional basis (typically 40-60% allocation) to enable them to serve multiple engagements simultaneously while maintaining deep involvement in key decisions and deliverables.

Tier 2 — Core Delivery Team (approximately 60-70% of total effort): This tier includes senior and intermediate developers, analysts, testers, and technical specialists who perform the majority of hands-on delivery work. These resources are assigned on a full-time basis (100% allocation) for the duration of their engagement, ensuring continuity and deep domain knowledge.

Tier 3 — Specialized Support (approximately 10-15% of total effort): This tier includes specialists engaged for specific tasks or phases — cybersecurity assessors, accessibility specialists, performance engineers, database administrators, and technical writers. These resources are engaged on an as-needed basis aligned with the project schedule.

Resource Categories and Qualifications: For each resource category specified in the Statement of Work, we propose personnel who meet or exceed the mandatory qualifications and bring significant rated criteria strengths. Our selection criteria prioritize: years of experience in the specific role within Government of Canada environments; depth and recency of relevant technical skills; security clearance level and currency; official language proficiency; relevant certifications (PMP, ITIL, AWS/Azure/GCP, CISSP, TOGAF, etc.); and demonstrated ability to work effectively within GC governance and cultural contexts.

Resource Substitution: We understand that resource continuity is important to the client. Our proposed key personnel are committed to this engagement for its full duration. In the event that a resource substitution becomes necessary (due to resignation, medical leave, or other unforeseen circumstances), we commit to providing a replacement of equal or greater qualifications within [X] business days. The proposed replacement will be submitted to the Technical Authority for approval before assignment, along with a transition plan to minimize knowledge loss and service disruption.

Surge Capacity: In addition to the core team, we maintain surge capacity to respond to urgent requirements or workload peaks. Our surge resources are pre-vetted, security-cleared professionals who can be mobilized within [X] business days. We maintain a surge bench of approximately [X]% above steady-state staffing levels to ensure responsiveness.',
    ARRAY['541512', '541519', '561320'],
    ARRAY['PSPC', 'SSC', 'DND', 'CRA', 'ESDC', 'TBS']
),

-- 38. Key Personnel Resume Format
(
    'Key Personnel Resume Template',
    'staffing',
    'The following resume format is used to present the qualifications of key personnel proposed for this engagement, aligned with the evaluation criteria specified in the Request for Proposal. Each resume demonstrates how the proposed individual meets the mandatory requirements and contributes to rated criteria.

[RESOURCE NAME]
Proposed Role: [Role as defined in SOW]
Security Clearance: [Level] — [Status: Valid/In Process] — Expiry: [Date]
Official Language Proficiency: English [Level] / French [Level]
Years of IT Experience: [Total Years]
Years of GC Experience: [Years in Government of Canada environments]
Availability: [Full-time/Part-time — %] commencing [Date]

Education:
- [Degree, Institution, Year]
- [Degree, Institution, Year]

Professional Certifications:
- [Certification Name] — [Issuing Body] — [Year Obtained] — [Expiry/Renewal Date]
- [Certification Name] — [Issuing Body] — [Year Obtained] — [Expiry/Renewal Date]
(List all relevant certifications including PMP, PRINCE2, ITIL, AWS/Azure/GCP, CISSP, CISM, TOGAF, CPACC, Scrum Master, SAFe, etc.)

Technical Skills Summary:
[Organized by category — Programming Languages, Frameworks, Cloud Platforms, Databases, Tools, Methodologies — with proficiency level and years of experience for each]

Relevant Project Experience:

Project 1: [Project Title]
Client: [Department Name]
Role: [Specific role on this project]
Period: [Start — End]
Contract Value: $[Value] (team size: [X])
Description: [2-3 paragraphs describing the project scope, the individual''s specific responsibilities, key contributions, technologies used, and outcomes achieved. Focus on demonstrating how this experience is relevant to the mandatory and rated criteria in the current RFP. Include quantifiable achievements where possible — e.g., "Led a team of 8 developers to deliver 12 sprints on schedule with zero critical defects in production" or "Designed a cloud architecture that reduced infrastructure costs by 35% while improving availability from 99.5% to 99.99%."]

Project 2: [Project Title]
[Same format as above — include 3-5 relevant project experiences, prioritized by relevance to the current requirement]

Project 3: [Project Title]
[Same format]

Professional Development:
- [Training Course/Conference — Institution — Year]
- [Relevant professional activities: speaking engagements, publications, committee memberships, mentoring]

References:
[Available upon request — minimum 2 Government of Canada client references who can speak to the individual''s performance on relevant projects]

Note on Resume Accuracy: [Company Name] certifies that the information presented in this resume is accurate and complete. The proposed individual is aware of and has consented to their nomination for this engagement. [Company Name] commits that this individual will be assigned to the engagement as proposed and will not be substituted without prior written approval from the Technical Authority.',
    ARRAY['541512', '541511', '541519'],
    ARRAY['PSPC', 'SSC', 'DND', 'CRA', 'ESDC']
),

-- 39. Subcontractor Management Approach
(
    'Subcontractor Management Approach',
    'staffing',
    '[Company Name] leverages strategic subcontracting relationships to extend our capacity, access specialized expertise, and support Government of Canada policy objectives including Indigenous procurement targets. Our subcontractor management approach ensures that subcontracted resources deliver the same quality, security compliance, and professionalism as our direct employees.

Subcontractor Selection: Our subcontractor selection process is rigorous and multi-dimensional. We evaluate potential subcontractors against the following criteria: technical capability and relevant experience (with emphasis on Government of Canada experience); security clearance status and ability to obtain required clearances; financial stability and business continuity (assessed through credit checks and financial statement review); quality management practices and certifications; insurance coverage (professional liability, commercial general liability, cyber liability); compliance with employment standards and labour laws; alignment with our values including commitment to diversity, equity, and Indigenous economic reconciliation; and reference checks with previous GC clients.

Teaming Agreements: Formal teaming agreements are executed with each subcontractor before engagement, defining roles and responsibilities, pricing and payment terms, intellectual property ownership (assigned to the Crown as required by the GC contract), confidentiality and security obligations, non-solicitation provisions, performance standards and remedies, dispute resolution mechanisms, and termination provisions. Teaming agreements flow down all relevant obligations from the prime contract, ensuring that subcontractors are bound by the same security, privacy, Official Languages, accessibility, and reporting requirements.

Performance Management: Subcontractor performance is managed through the same mechanisms applied to our direct employees. Subcontractor resources are integrated into project teams and participate in all team ceremonies (stand-ups, sprint planning, retrospectives). Performance is evaluated through sprint velocity and quality metrics, peer and client feedback, timesheet accuracy and administrative compliance, and adherence to security and confidentiality requirements. Underperforming subcontractor resources are addressed through direct feedback to the subcontractor firm, performance improvement plans, and replacement if performance does not improve to acceptable levels.

Security and Compliance: All subcontractor personnel assigned to Government of Canada work hold valid security clearances at the required level, processed through the Contract Security Program. Subcontractor firms hold valid Organization Security Clearances where required. We verify clearance status before assignment and monitor clearance currency throughout the engagement. Subcontractor personnel complete the same security orientation and are bound by the same security obligations as our direct employees.

Risk Management: Key risks associated with subcontracting are actively managed. Subcontractor availability risk is mitigated by maintaining relationships with multiple qualified firms for each capability area. Key-person risk is mitigated by ensuring knowledge sharing between subcontractor and direct employee team members. Quality risk is mitigated by applying consistent quality standards regardless of employment relationship. Financial risk is mitigated by linking subcontractor payments to prime contract payment receipt (pay-when-paid provisions) and maintaining working capital reserves.

Reporting: We report on subcontractor utilization in our monthly financial and resource reports, including the percentage of contract value performed by each subcontractor, any subcontractor performance issues, and Indigenous subcontractor participation metrics.',
    ARRAY['541512', '541519', '561320'],
    ARRAY['PSPC', 'SSC', 'DND', 'CRA', 'ESDC']
),

-- 40. Surge Capacity Plan
(
    'Surge Capacity Plan',
    'staffing',
    '[Company Name]''s Surge Capacity Plan describes our approach to rapidly scaling resources to meet urgent or unanticipated increases in workload. We recognize that Government of Canada departments operate in a dynamic environment where priorities can shift rapidly due to policy changes, machinery of government transitions, security incidents, or emerging operational requirements. Our surge capability ensures that we can respond quickly and effectively to these situations.

Surge Capacity Inventory: We maintain a pre-qualified surge resource pool of [X]+ professionals across all resource categories defined in this contract. Surge resources are pre-vetted through our standard qualification process (technical assessment, reference checks, GC experience evaluation) and maintain active Government of Canada security clearances. Our surge pool includes both [Company Name] employees (currently assigned to other engagements with flexibility clauses in their assignments) and pre-qualified subcontractor personnel from our teaming partner network.

Mobilization Timelines: Our surge mobilization capability is tiered based on the urgency and scale of the requirement:

Tier 1 — Immediate Response (1-3 business days): For urgent requirements (e.g., security incidents, critical system failures, emergency policy implementations), we can mobilize 2-4 senior resources from our bench and current engagements within 1-3 business days. These resources hold active clearances and have recent GC experience.

Tier 2 — Rapid Scale-Up (5-10 business days): For planned workload increases or priority projects, we can mobilize 5-15 additional resources within 5-10 business days. These resources are drawn from our surge pool and may require brief onboarding to the specific departmental environment.

Tier 3 — Sustained Augmentation (15-30 business days): For longer-term resource augmentation (e.g., new project phases, expanded scope), we can mobilize 15-30+ resources within 15-30 business days, including resources who may require new or upgraded security clearances (processing times subject to PSPC timelines).

Surge Activation Process: When [Department Name] identifies a surge requirement, the process follows these steps: the Technical Authority communicates the requirement (scope, resource categories, timeline, duration) to the [Company Name] Client Relationship Manager; within 24 hours, we provide a Surge Response Plan identifying proposed resources, mobilization timeline, and any constraints; upon approval, we commence mobilization activities including resource assignment, onboarding scheduling, and access provisioning; surge resources complete an accelerated onboarding process (1-3 days depending on complexity) that covers essential project context, tools, and procedures; and surge resources are integrated into the existing team structure under the Project Manager''s coordination.

Knowledge Management for Surge: To enable rapid onboarding of surge resources, we maintain current project documentation, architecture diagrams, development environment setup guides, coding standards, and operational runbooks. New team member onboarding packages are pre-built and regularly updated so that surge resources can become productive quickly.

Surge Cost Management: Surge resources are provided at the same approved contract rates as steady-state resources — there are no premium charges for short-notice mobilization. Where surge requirements extend beyond the contracted resource ceiling, we work with the Contracting Authority to process contract amendments before exceeding authorized expenditure levels.

De-Surge Planning: When surge requirements subside, we execute an orderly de-surge process that includes knowledge transfer from surge resources to the steady-state team, documentation updates to capture any new information or procedures, graceful reassignment of surge resources to other engagements, and lessons learned to improve future surge response capability.',
    ARRAY['541512', '541519', '561320'],
    ARRAY['PSPC', 'SSC', 'DND', 'CRA', 'ESDC', 'TBS']
);
