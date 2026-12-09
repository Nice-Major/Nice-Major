"""
Role Competency Taxonomy and Keyword Extraction Engine.
Module: engine.competency
Feature: F04 (Role Competency & Keyword Extraction)

Provides:
- 8-role technical competency taxonomy mapping skills, weights, and certifications.
- High-performance keyword and technical requirement extractor with HTML/DOM sanitization.
- Required certification parser and target role detector.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple


# ============================================================================
# 1. 8-Role Competency Taxonomy Definitions
# ============================================================================

@dataclass
class RoleTaxonomyEntry:
    """Defines competency mapping, weights, and keywords for a target role."""
    title: str
    role_key: str
    parent_lens: str  # devops, architect, infra, support
    headline: str
    summary: str
    core_technologies: List[str]
    secondary_technologies: List[str]
    required_certifications: List[str]
    domain_weights: Dict[str, float]
    aliases: List[str] = field(default_factory=list)

    @property
    def core_skills(self) -> List[str]:
        return self.core_technologies

    @property
    def skills(self) -> List[str]:
        return self.core_technologies

    @property
    def certifications(self) -> List[str]:
        return self.required_certifications

    def __getitem__(self, item: str) -> Any:
        if hasattr(self, item):
            return getattr(self, item)
        raise KeyError(item)

    def __contains__(self, item: str) -> bool:
        return hasattr(self, item)

    def get(self, item: str, default: Any = None) -> Any:
        return getattr(self, item, default)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "role_key": self.role_key,
            "parent_lens": self.parent_lens,
            "headline": self.headline,
            "summary": self.summary,
            "core_technologies": list(self.core_technologies),
            "core_skills": list(self.core_technologies),
            "skills": list(self.core_technologies),
            "secondary_technologies": list(self.secondary_technologies),
            "required_certifications": list(self.required_certifications),
            "certifications": list(self.required_certifications),
            "domain_weights": dict(self.domain_weights),
            "aliases": list(self.aliases),
        }


ROLE_ENTRIES: List[RoleTaxonomyEntry] = [
    RoleTaxonomyEntry(
        title="Cloud Solutions Architect",
        role_key="cloud_solutions_architect",
        parent_lens="architect",
        headline="Cloud Solutions Architect & Multi-Cloud Platform Specialist",
        summary="Cloud Solutions Architect with 5+ years experience designing enterprise multi-cloud architectures across AWS and Azure.",
        core_technologies=[
            "AWS", "Microsoft Azure", "Multi-Cloud", "Well-Architected Framework",
            "Microservices", "Terraform", "Kubernetes", "AKS", "EKS", "FinOps",
            "High Availability", "Disaster Recovery", "Private Endpoints"
        ],
        secondary_technologies=["ARM", "Bicep", "Docker", "Python", "CloudWatch", "Azure Monitor"],
        required_certifications=["AWS Certified Solutions Architect", "AWS Certified Cloud Practitioner", "Bachelor of Science in Computer Science"],
        domain_weights={
            "cloud_architecture": 0.35,
            "containerization_kubernetes": 0.20,
            "iac_automation": 0.20,
            "observability_monitoring": 0.15,
            "systems_linux_windows": 0.10,
        },
        aliases=[
            "cloud solutions architect", "cloud architect", "enterprise cloud architect",
            "multi-cloud architect", "solutions architect", "ai cloud platform architect",
            "principal cloud architect", "principal cloud solutions architect",
            "ai fellow", "ai solutions architect"
        ],
    ),
    RoleTaxonomyEntry(
        title="Cloud Infrastructure Engineer",
        role_key="cloud_infrastructure_engineer",
        parent_lens="infra",
        headline="Cloud Infrastructure Engineer & Hybrid Systems Specialist",
        summary="Infrastructure Engineer with 5+ years experience administering Linux/Windows systems, enterprise networks, and cloud compute.",
        core_technologies=[
            "AWS", "Microsoft Azure", "Linux", "Ubuntu Server", "Windows Server",
            "Terraform", "Bash", "PowerShell", "VPN Gateway", "VNet Peering",
            "Network Security Groups", "Virtualization", "Patch Management"
        ],
        secondary_technologies=["Docker", "Active Directory", "CloudWatch", "Azure Monitor", "Storage Accounts"],
        required_certifications=["AWS Certified Solutions Architect", "AWS Certified Cloud Practitioner"],
        domain_weights={
            "cloud_architecture": 0.30,
            "systems_linux_windows": 0.30,
            "iac_automation": 0.20,
            "observability_monitoring": 0.10,
            "containerization_kubernetes": 0.10,
        },
        aliases=[
            "cloud infrastructure engineer", "infrastructure engineer", "cloud systems engineer",
            "cloud systems administrator", "hybrid cloud administrator", "cloud infra engineer",
            "senior cloud infrastructure engineer", "infrastructure operations engineer",
            "systems engineer", "network engineer", "network administrator"
        ],
    ),
    RoleTaxonomyEntry(
        title="Cloud Engineer",
        role_key="cloud_engineer",
        parent_lens="architect",
        headline="Cloud Engineer & Platform Operations Specialist",
        summary="Cloud Engineer with 5+ years experience deploying, automating, and operating cloud workloads across AWS and Microsoft Azure.",
        core_technologies=[
            "AWS", "Microsoft Azure", "Docker", "Kubernetes", "Terraform",
            "CI/CD", "GitHub Actions", "Azure DevOps", "Azure App Service", "CloudWatch"
        ],
        secondary_technologies=["Bash", "Python", "PowerShell", "Azure Monitor", "Linux"],
        required_certifications=["AWS Certified Cloud Practitioner", "AWS Certified Solutions Architect"],
        domain_weights={
            "cloud_architecture": 0.30,
            "iac_automation": 0.25,
            "dev_sec_ops": 0.20,
            "containerization_kubernetes": 0.15,
            "observability_monitoring": 0.10,
        },
        aliases=[
            "cloud engineer", "associate cloud engineer", "senior cloud engineer",
            "cloud operations engineer", "cloud platform engineer"
        ],
    ),
    RoleTaxonomyEntry(
        title="Dev(Sec)Ops Engineer",
        role_key="devsecops_engineer",
        parent_lens="devops",
        headline="Dev(Sec)Ops Engineer & AI Platform Architect",
        summary="DevOps Engineer with 5+ years experience specializing in Kubernetes orchestration, declarative IaC, and automated DevSecOps CI/CD pipelines.",
        core_technologies=[
            "Kubernetes", "Docker", "Terraform", "CI/CD", "GitHub Actions",
            "Azure DevOps", "DevSecOps", "Podman", "Bicep", "ARM",
            "Static Analysis", "Vulnerability Scanning", "Zero Downtime"
        ],
        secondary_technologies=["Jenkins", "Helm", "GitOps", "Python", "Bash", "Prometheus", "Grafana"],
        required_certifications=["KCNA", "Kubernetes and Cloud Native Associate", "AWS Certified Developer"],
        domain_weights={
            "dev_sec_ops": 0.30,
            "containerization_kubernetes": 0.25,
            "iac_automation": 0.25,
            "observability_monitoring": 0.10,
            "cloud_architecture": 0.10,
        },
        aliases=[
            "devops engineer", "devsecops engineer", "dev(sec)ops engineer",
            "dev(sec)ops", "platform engineer", "site reliability engineer", "sre",
            "senior devops engineer", "senior devsecops engineer", "senior devops & platform engineer",
            "platform operations engineer", "platform reliability engineer", "cloud security engineer"
        ],
    ),
    RoleTaxonomyEntry(
        title="System Administrator",
        role_key="system_administrator",
        parent_lens="infra",
        headline="Systems Administrator (Linux / Windows)",
        summary="Systems Administrator with 5+ years experience managing Linux and Windows server fleets, kernel performance tuning, and access control.",
        core_technologies=[
            "Linux", "Ubuntu Server", "RHEL", "Windows Server", "Bash",
            "PowerShell", "Active Directory", "SSH", "systemd", "cron",
            "OS Patching", "System Hardening", "Disaster Recovery"
        ],
        secondary_technologies=["Networking", "DNS", "DHCP", "NFS", "Hyper-V", "AWS EC2", "Azure VMs"],
        required_certifications=["AWS Certified Cloud Practitioner", "ITIL Foundation"],
        domain_weights={
            "systems_linux_windows": 0.40,
            "iac_automation": 0.20,
            "observability_monitoring": 0.20,
            "cloud_architecture": 0.15,
            "dev_sec_ops": 0.05,
        },
        aliases=[
            "system administrator", "systems administrator", "sysadmin",
            "linux system administrator", "windows system administrator", "linux systems engineer",
            "linux & windows systems administrator"
        ],
    ),
    RoleTaxonomyEntry(
        title="IT Specialist/Administrator",
        role_key="it_specialist_administrator",
        parent_lens="support",
        headline="IT Specialist / Enterprise Systems Administrator",
        summary="IT Specialist with 5+ years experience managing corporate IT infrastructure, identity systems, and hardware logistics.",
        core_technologies=[
            "Active Directory", "Azure AD", "Entra ID", "Microsoft 365",
            "ITSM", "ITIL", "Hardware Diagnostics", "Network Routing",
            "Helpdesk", "User Lifecycle", "SOP Documentation"
        ],
        secondary_technologies=["PowerShell", "Windows 11", "Ubuntu Desktop", "VPN", "MFA", "Asset Management"],
        required_certifications=["ITIL Foundation"],
        domain_weights={
            "systems_linux_windows": 0.35,
            "observability_monitoring": 0.25,
            "cloud_architecture": 0.20,
            "iac_automation": 0.15,
            "dev_sec_ops": 0.05,
        },
        aliases=[
            "it specialist", "it administrator", "it specialist/administrator",
            "it systems specialist", "corporate it administrator", "it support specialist",
            "senior it specialist & systems administrator"
        ],
    ),
    RoleTaxonomyEntry(
        title="Technical Support Engineer",
        role_key="technical_support_engineer",
        parent_lens="support",
        headline="L3 Technical Cloud Support Engineer & Diagnostics Lead",
        summary="L3 Technical Support Engineer achieving a verified 99% first-day resolution rate on Microsoft Azure App Service and distributed cloud workloads.",
        core_technologies=[
            "Azure App Service", "L3 Support", "Root-Cause Analysis", "RCA",
            "Distributed Tracing", "Telemetry", "Azure Monitor", "Application Insights",
            "CloudWatch", "CSAT", "TsG", "SLA Adherence"
        ],
        secondary_technologies=["Bash", "PowerShell", "HTTP/REST", "SQL", "Log Analytics", "Kusto"],
        required_certifications=["AWS Certified Developer", "AWS Certified Solutions Architect", "ITIL Foundation"],
        domain_weights={
            "observability_monitoring": 0.35,
            "cloud_architecture": 0.30,
            "systems_linux_windows": 0.20,
            "iac_automation": 0.15,
        },
        aliases=[
            "technical support engineer", "l3 technical support engineer",
            "cloud support engineer", "l3 cloud escalation engineer",
            "application support engineer", "support engineer",
            "l3 technical cloud support engineer", "service desk engineer", "service desk analyst",
            "help desk engineer", "desktop support engineer", "it support engineer"
        ],
    ),
    RoleTaxonomyEntry(
        title="Azure/AWS DevOps Engineer",
        role_key="azure_aws_devops_engineer",
        parent_lens="devops",
        headline="Multi-Cloud DevOps Engineer (Azure & AWS)",
        summary="DevOps Engineer with 5+ years experience building unified automation pipelines across both Microsoft Azure and Amazon Web Services estates.",
        core_technologies=[
            "Azure DevOps", "AWS", "Microsoft Azure", "GitHub Actions",
            "Kubernetes", "AKS", "EKS", "Terraform", "Bicep", "ARM",
            "AWS CodePipeline", "CloudWatch", "Azure Monitor"
        ],
        secondary_technologies=["Docker", "Bash", "Python", "PowerShell", "IAM", "RBAC", "Helm"],
        required_certifications=["KCNA", "AWS Certified Solutions Architect", "AWS Certified Developer"],
        domain_weights={
            "dev_sec_ops": 0.30,
            "cloud_architecture": 0.30,
            "containerization_kubernetes": 0.20,
            "iac_automation": 0.20,
        },
        aliases=[
            "azure/aws devops engineer", "aws/azure devops engineer",
            "multi-cloud devops engineer", "azure devops engineer", "aws devops engineer"
        ],
    ),
]

ROLE_TAXONOMY: Dict[str, RoleTaxonomyEntry] = {entry.title: entry for entry in ROLE_ENTRIES}


def get_role_taxonomy() -> Dict[str, Any]:
    """
    Returns the full 8-role technical competency taxonomy dictionary.
    Includes entries keyed by canonical title, role_key, and normalized name.
    """
    tax: Dict[str, Any] = {}
    for entry in ROLE_ENTRIES:
        # Title key e.g. "Cloud Solutions Architect"
        tax[entry.title] = entry
        # Snake-case key e.g. "cloud_solutions_architect"
        tax[entry.role_key] = entry
        # Normalized key without parentheses/slashes e.g. "devsecops engineer"
        norm_key = entry.title.lower().replace("(", "").replace(")", "").replace("/", " ")
        if norm_key not in tax:
            tax[norm_key] = entry
    return tax


# ============================================================================
# 2. Canonical Keywords & Terminology Map
# ============================================================================

# Maps lowercase variants and acronyms to canonical presentation names
CANONICAL_TECH_MAP: Dict[str, str] = {
    # Containers & Kubernetes
    "kubernetes": "Kubernetes",
    "k8s": "Kubernetes",
    "kcna": "KCNA",
    "docker": "Docker",
    "podman": "Podman",
    "helm": "Helm",
    "container": "Container",
    "containers": "Container",
    "containerization": "Container",
    "aks": "AKS",
    "eks": "EKS",

    # Cloud Platforms
    "aws": "AWS",
    "amazon web services": "AWS",
    "azure": "Azure",
    "microsoft azure": "Azure",
    "multi-cloud": "Multi-Cloud",
    "multicloud": "Multi-Cloud",
    "hybrid cloud": "Hybrid Cloud",
    "azure app service": "Azure App Service",
    "app service": "Azure App Service",
    "ec2": "EC2",
    "s3": "S3",
    "vpc": "VPC",
    "vnet": "VNet",
    "iam": "IAM",
    "finops": "FinOps",
    "well-architected": "Well-Architected",
    "well-architected framework": "Well-Architected",
    "microservices": "Microservices",

    # IaC & Automation
    "terraform": "Terraform",
    "iac": "IaC",
    "infrastructure as code": "IaC",
    "bicep": "Bicep",
    "arm": "ARM",
    "arm/bicep": "ARM/Bicep",

    # CI/CD & DevSecOps
    "ci/cd": "CI/CD",
    "cicd": "CI/CD",
    "github actions": "GitHub Actions",
    "azure devops": "Azure DevOps",
    "jenkins": "Jenkins",
    "gitops": "GitOps",
    "devops": "DevOps",
    "devsecops": "DevSecOps",
    "shift-left": "Shift-Left",
    "vulnerability scanning": "Vulnerability Scanning",
    "static analysis": "Static Analysis",
    "zero downtime": "Zero Downtime",

    # Systems, Scripting & Languages
    "linux": "Linux",
    "ubuntu": "Ubuntu",
    "ubuntu server": "Ubuntu Server",
    "rhel": "RHEL",
    "windows": "Windows",
    "windows server": "Windows Server",
    "bash": "Bash",
    "powershell": "PowerShell",
    "python": "Python",
    "golang": "Golang",
    "rust": "Rust",
    "ansible": "Ansible",
    "gcp": "Google Cloud Platform (GCP)",
    "google cloud": "Google Cloud Platform (GCP)",
    "active directory": "Active Directory",
    "azure ad": "Azure AD",
    "entra id": "Entra ID",
    "ssh": "SSH",
    "systemd": "systemd",

    # Observability, Reliability & Support
    "azure monitor": "Azure Monitor",
    "cloudwatch": "CloudWatch",
    "application insights": "Application Insights",
    "prometheus": "Prometheus",
    "grafana": "Grafana",
    "sla": "SLA",
    "uptime": "Uptime",
    "rca": "RCA",
    "root cause": "RCA",
    "root cause analysis": "RCA",
    "root-cause analysis": "RCA",
    "csat": "CSAT",
    "tsg": "TsG",
    "telemetry": "Telemetry",
    "support": "Support",
    "incident management": "Incident Management",

    # AI, ML & Data Engineering
    "azure openai": "Azure OpenAI",
    "openai": "Azure OpenAI",
    "llm": "Large Language Models (LLMs)",
    "llms": "Large Language Models (LLMs)",
    "large language models": "Large Language Models (LLMs)",
    "language models": "Large Language Models (LLMs)",
    "machine learning": "Machine Learning (ML)",
    "predictive analytics": "Predictive Analytics",
    "data pipelines": "Data Pipelines",
    "data engineering": "Data Pipelines",
    "retrieval": "RAG & Knowledge Retrieval",
    "version control": "Git & Version Control",
    "software engineering": "Software Engineering",
    "decision-support": "AI Decision-Support Systems",
    "decision support": "AI Decision-Support Systems",
    "databricks": "Azure Databricks",
    "copilot": "Microsoft Copilot",
    "fine-tuning": "LLM Fine-Tuning",
    "statistical modeling": "Statistical Modeling",

    # CyberOps, Security Monitoring & SOC Operations
    "cyberops": "Cisco CyberOps",
    "cbrops": "Cisco CyberOps",
    "siem": "SIEM & Security Monitoring",
    "soc": "SOC Operations",
    "nist 800-61": "NIST SP 800-61 Incident Response",
    "incident response": "Incident Response (NIST 800-61)",
    "mitre att&ck": "MITRE ATT&CK",
    "ids/ips": "IDS/IPS Intrusion Analysis",
    "wireshark": "Packet Analysis (Wireshark/tcpdump)",
    "tcpdump": "Packet Analysis (Wireshark/tcpdump)",
    "netflow": "NetFlow Telemetry",
    "edr": "Endpoint Detection & Response (EDR)",
    "threat intelligence": "Threat Intelligence",

    # Expanded Market Skills (+95 real-world tools for accurate gap analysis)
    # Languages & APIs
    "java": "Java",
    "go lang": "Golang",
    "typescript": "TypeScript",
    "javascript": "JavaScript",
    "node.js": "Node.js",
    "nodejs": "Node.js",
    "c#": "C#",
    "csharp": "C#",
    "c++": "C++",
    ".net": ".NET",
    "dotnet": ".NET",
    "ruby": "Ruby",
    "php": "PHP",
    "scala": "Scala",
    "kotlin": "Kotlin",
    "sql": "SQL",
    "graphql": "GraphQL",
    "grpc": "gRPC",

    # Databases, Streaming & Data Platforms
    "postgresql": "PostgreSQL",
    "postgres": "PostgreSQL",
    "mysql": "MySQL",
    "mariadb": "MariaDB",
    "mongodb": "MongoDB",
    "redis": "Redis",
    "elasticsearch": "Elasticsearch",
    "opensearch": "OpenSearch",
    "dynamodb": "DynamoDB",
    "cassandra": "Apache Cassandra",
    "snowflake": "Snowflake",
    "bigquery": "BigQuery",
    "redshift": "Amazon Redshift",
    "kafka": "Apache Kafka",
    "apache kafka": "Apache Kafka",
    "rabbitmq": "RabbitMQ",
    "nats": "NATS",
    "apache spark": "Apache Spark",
    "pyspark": "Apache Spark",
    "airflow": "Apache Airflow",
    "apache airflow": "Apache Airflow",
    "dbt": "dbt",
    "clickhouse": "ClickHouse",
    "cockroachdb": "CockroachDB",

    # Cloud-Native, Containers & Networking Ecosystem
    "openshift": "OpenShift",
    "rancher": "Rancher",
    "nomad": "HashiCorp Nomad",
    "istio": "Istio",
    "linkerd": "Linkerd",
    "envoy": "Envoy Proxy",
    "cilium": "Cilium",
    "calico": "Calico",
    "argocd": "ArgoCD",
    "argo cd": "ArgoCD",
    "fluxcd": "FluxCD",
    "flux cd": "FluxCD",
    "kustomize": "Kustomize",
    "crossplane": "Crossplane",
    "pulumi": "Pulumi",
    "cloudformation": "AWS CloudFormation",
    "aws cdk": "AWS CDK",
    "aws sam": "AWS SAM",
    "aws lambda": "AWS Lambda",
    "api gateway": "API Gateway",
    "ecs": "AWS ECS",
    "fargate": "AWS Fargate",
    "route53": "Route 53",
    "cloudfront": "Amazon CloudFront",
    "cloudflare": "Cloudflare",
    "nginx": "NGINX",
    "haproxy": "HAProxy",
    "traefik": "Traefik",
    "vmware": "VMware",
    "vsphere": "VMware vSphere",
    "proxmox": "Proxmox",
    "openstack": "OpenStack",
    "gke": "Google Kubernetes Engine (GKE)",
    "cloud run": "Google Cloud Run",

    # CI/CD, Configuration Management & Secrets
    "gitlab ci": "GitLab CI",
    "gitlab-ci": "GitLab CI",
    "circleci": "CircleCI",
    "bitbucket pipelines": "Bitbucket Pipelines",
    "spinnaker": "Spinnaker",
    "tekton": "Tekton",
    "packer": "HashiCorp Packer",
    "vagrant": "Vagrant",
    "chef infra": "Chef",
    "puppet": "Puppet",
    "saltstack": "SaltStack",
    "hashicorp vault": "HashiCorp Vault",
    "consul": "HashiCorp Consul",
    "aws secrets manager": "AWS Secrets Manager",
    "secrets manager": "AWS Secrets Manager",
    "azure key vault": "Azure Key Vault",
    "key vault": "Azure Key Vault",
    "github oidc": "GitHub OIDC",
    "sonarqube": "SonarQube",
    "snyk": "Snyk",
    "trivy": "Trivy",
    "falco": "Falco",
    "open policy agent": "Open Policy Agent (OPA)",
    "checkov": "Checkov",

    # Observability, APM & Incident Tooling
    "datadog": "Datadog",
    "splunk": "Splunk",
    "new relic": "New Relic",
    "dynatrace": "Dynatrace",
    "pagerduty": "PagerDuty",
    "opsgenie": "Opsgenie",
    "opentelemetry": "OpenTelemetry",
    "otel": "OpenTelemetry",
    "jaeger": "Jaeger",
    "zipkin": "Zipkin",
    "loki": "Grafana Loki",
    "grafana tempo": "Grafana Tempo",
    "thanos": "Thanos",
    "fluentd": "Fluentd",
    "fluent bit": "Fluent Bit",
    "logstash": "Logstash",
    "kibana": "Kibana",
    "elastic stack": "Elastic Stack",
    "elk stack": "Elastic Stack",
    "sentry": "Sentry",
    "zabbix": "Zabbix",
    "nagios": "Nagios",

    # Modern AI / ML / LLMOps Stack
    "pytorch": "PyTorch",
    "tensorflow": "TensorFlow",
    "scikit-learn": "Scikit-learn",
    "hugging face": "Hugging Face",
    "huggingface": "Hugging Face",
    "langchain": "LangChain",
    "llamaindex": "LlamaIndex",
    "vllm": "vLLM",
    "ollama": "Ollama",
    "mlflow": "MLflow",
    "kubeflow": "Kubeflow",
    "ray serve": "Ray",
    "nvidia triton": "NVIDIA Triton",
    "cuda": "CUDA",
    "pinecone": "Pinecone",
    "qdrant": "Qdrant",
    "weaviate": "Weaviate",
    "pgvector": "pgvector",
    "aws bedrock": "AWS Bedrock",
    "sagemaker": "AWS SageMaker",
    "vertex ai": "Google Vertex AI",

    # Security & Compliance Frameworks
    "soc 2": "SOC 2",
    "soc2": "SOC 2",
    "iso 27001": "ISO 27001",
    "hipaa": "HIPAA",
    "pci-dss": "PCI-DSS",
    "pci dss": "PCI-DSS",
    "gdpr": "GDPR",
    "fedramp": "FedRAMP",
    "zero trust": "Zero Trust",
    "zero-trust": "Zero Trust",
    "okta": "Okta",
    "oauth2": "OAuth2",
    "oidc": "OIDC",
    "saml": "SAML",
    "rbac": "RBAC",
    "waf": "WAF",
}

# Certifications lookup
CERT_SYNONYMS: Dict[str, str] = {
    "kcna": "Kubernetes and Cloud Native Associate (KCNA)",
    "kubernetes and cloud native associate": "Kubernetes and Cloud Native Associate (KCNA)",
    "cka": "Certified Kubernetes Administrator (CKA)",
    "ckad": "Certified Kubernetes Application Developer (CKAD)",
    "aws solutions architect": "AWS Certified Solutions Architect",
    "aws certified solutions architect": "AWS Certified Solutions Architect",
    "aws developer": "AWS Certified Developer",
    "aws certified developer": "AWS Certified Developer",
    "aws cloud practitioner": "AWS Certified Cloud Practitioner",
    "aws certified cloud practitioner": "AWS Certified Cloud Practitioner",
    "itil": "ITIL Foundation",
    "itil foundation": "ITIL Foundation",
    "itil v4": "ITIL Foundation",
    "cyberops": "Cisco Certified CyberOps Associate",
    "cisco cyberops": "Cisco Certified CyberOps Associate",
    "cbrops": "Cisco Certified CyberOps Associate",
    "200-201": "Cisco Certified CyberOps Associate",
    "b.sc.": "Bachelor of Science (B.Sc.) in Computer Science",
    "bsc": "Bachelor of Science (B.Sc.) in Computer Science",
    "bachelor": "Bachelor of Science (B.Sc.) in Computer Science",
    "degree in computer science": "Bachelor of Science (B.Sc.) in Computer Science",
    "az-104": "Microsoft Certified: Azure Administrator Associate",
    "az-305": "Microsoft Certified: Azure Solutions Architect Expert",
    "az-400": "Microsoft Certified: DevOps Engineer Expert",
}


# ============================================================================
# 3. Extraction & Classification Functions
# ============================================================================

def clean_html(text: str) -> str:
    """Strips HTML/DOM tags and decodes entities safely."""
    if not text:
        return ""
    unescaped = html.unescape(text)
    cleaned = re.sub(r"<[^>]+>", " ", unescaped)
    return cleaned


# Precompile regex patterns for performance on repeated queries
_REGEX_CACHE: Dict[str, re.Pattern] = {}

def _get_boundary_regex(term: str) -> re.Pattern:
    if term not in _REGEX_CACHE:
        # If term has non-word chars like "ci/cd", word boundaries need special handling
        pattern = r"(?<![a-zA-Z0-9])" + re.escape(term) + r"(?![a-zA-Z0-9])"
        _REGEX_CACHE[term] = re.compile(pattern, re.IGNORECASE)
    return _REGEX_CACHE[term]


_SAFE_GO_LANG_RE = re.compile(
    r"(?:(?:Python|Java|Rust|TypeScript|JavaScript|C\+\+|C#|Ruby|Bash|Shell|Node\.js|Scala|Kotlin|Terraform|Kubernetes)[,\s/&+]+Go\b"
    r"|\bGo[,\s/&+]+(?:Python|Java|Rust|TypeScript|JavaScript|C\+\+|C#|Ruby|Bash|Shell|Node\.js|Scala|Kotlin|Terraform|Kubernetes|Kafka)\b"
    r"|\bGo\s+(?:programming|language|developer|engineer|microservices?|services?|backends?)\b)"
)

_STANDALONE_VAULT_RE = re.compile(r"(?<!key\s)\bvault\b", flags=re.IGNORECASE)

_NON_TECH_TITLE_BLOCKLIST_RE = re.compile(
    r"\b(?:sales|marketing|marketer|hr|human resources|recruiting|recruiter|talent acquisition|"
    r"copywriter|content writer|finance|accountant|accounting|legal|attorney|counsel|paralegal|"
    r"executive assistant|office manager|customer success|account executive|business development|"
    r"expansion lead|bdr|sdr|payroll|procurement|social media|brand manager|public relations|"
    r"graphic designer|ux designer|ui designer|product designer|pastry|chef|nurse|doctor|"
    r"physician|dentist|carpenter|plumber|realtor|barber)\b",
    flags=re.IGNORECASE,
)

_SENIORITY_MISMATCH_RE = re.compile(
    r"\b(?:junior|jr\.?|entry[- ]level|graduate|trainee|intern(?:ship)?|co[- ]?op|"
    r"vp|vice president|director|head of|chief|cto|cio|ciso)\b",
    flags=re.IGNORECASE,
)

_COMPOUND_TITLE_RULES: List[Tuple[Tuple[re.Pattern, ...], str]] = [
    # Dual-cloud DevOps
    (
        (
            re.compile(r"\b(?:azure|aws|multi[- ]cloud)\b", re.IGNORECASE),
            re.compile(r"\b(?:devops|devsecops)\b", re.IGNORECASE),
        ),
        "Azure/AWS DevOps Engineer",
    ),
    # Cloud / AI / Platform / Infrastructure Architect (including inverted "Azure Solutions Architect")
    (
        (
            re.compile(r"\b(?:aws|azure|gcp|cloud|multi[- ]cloud|ai|ml|genai|platform|infrastructure|enterprise|solutions)\b", re.IGNORECASE),
            re.compile(r"\barchitect\b", re.IGNORECASE),
        ),
        "Cloud Solutions Architect",
    ),
    # AI / ML Infrastructure & Platform Engineer
    (
        (
            re.compile(r"\b(?:ai|ml|genai)\b", re.IGNORECASE),
            re.compile(r"\b(?:infrastructure|platform|cloud|systems)\b", re.IGNORECASE),
            re.compile(r"\b(?:engineer|specialist|lead)\b", re.IGNORECASE),
        ),
        "Dev(Sec)Ops Engineer",
    ),
    # Kubernetes / MLOps / LLMOps / Terraform / DevOps / Production / Reliability Engineer
    (
        (
            re.compile(r"\b(?:kubernetes|k8s|mlops|llmops|gitops|terraform|iac|devsecops|devops|ci/cd|container|cloud[- ]native|production|reliability|sre|site reliability)\b", re.IGNORECASE),
            re.compile(r"\b(?:engineer|specialist|lead|developer)\b", re.IGNORECASE),
        ),
        "Dev(Sec)Ops Engineer",
    ),
    # AWS / Azure / Multi-Cloud Engineer
    (
        (
            re.compile(r"\b(?:aws|azure|gcp|multi[- ]cloud|cloud)\b", re.IGNORECASE),
            re.compile(r"\b(?:engineer|operations|ops|specialist)\b", re.IGNORECASE),
        ),
        "Cloud Engineer",
    ),
    # Systems / Linux / Windows / Hybrid Administrator
    (
        (
            re.compile(r"\b(?:linux|windows|unix|server|hybrid|network|infrastructure|systems?)\b", re.IGNORECASE),
            re.compile(r"\b(?:administrator|admin|sysadmin)\b", re.IGNORECASE),
        ),
        "System Administrator",
    ),
    # Infrastructure / Linux / Network / Virtualization Engineer
    (
        (
            re.compile(r"\b(?:infrastructure|systems?|linux|network|virtualization|datacenter|data center)\b", re.IGNORECASE),
            re.compile(r"\b(?:engineer|specialist)\b", re.IGNORECASE),
        ),
        "Cloud Infrastructure Engineer",
    ),
    # Technical / Cloud / L2 / L3 / Production / Escalation / Application Support
    (
        (
            re.compile(r"\b(?:technical|cloud|application|production|l2|l3|escalation|customer reliability|service desk|help desk|it)\b", re.IGNORECASE),
            re.compile(r"\b(?:support|escalation)\b", re.IGNORECASE),
        ),
        "Technical Support Engineer",
    ),
    # IT Specialist / IT Systems / Enterprise IT
    (
        (
            re.compile(r"\b(?:it|enterprise it|corporate it)\b", re.IGNORECASE),
            re.compile(r"\b(?:administrator|admin|specialist|engineer|operations|systems)\b", re.IGNORECASE),
        ),
        "IT Specialist/Administrator",
    ),
]


def evaluate_title_alignment(title: str) -> Tuple[float, str]:
    """
    Deterministic compound token-rule title matcher with explicit non-tech blocklist.
    Returns (title_score, matched_canonical_role):
    - 0.0: Non-tech blocklisted or unrelated title
    - 100.0: Exact target role alias with appropriate seniority
    - 85.0: Inverted/composite compound tech title match (e.g. 'Kubernetes Engineer', 'MLOps Engineer')
    - 72.0: Valid target role with seniority mismatch (Junior/Entry-Level/Director/VP/CTO)
    """
    if not title or not title.strip():
        return 0.0, ""

    # Cap header scan length for linear-time safety on giant single-line job descriptions
    cleaned_title = clean_html(title[:500]).strip()
    if not cleaned_title:
        return 0.0, ""

    # 1. Explicit non-tech blocklist always returns 0.0
    if _NON_TECH_TITLE_BLOCKLIST_RE.search(cleaned_title):
        return 0.0, ""

    title_lower = cleaned_title.lower()
    has_seniority_mismatch = bool(_SENIORITY_MISMATCH_RE.search(title_lower))

    # 2. Exact target alias match against ROLE_ENTRIES
    for role_entry in ROLE_ENTRIES:
        for alias in role_entry.aliases:
            if alias in title_lower and _get_boundary_regex(alias).search(title_lower):
                score = 72.0 if has_seniority_mismatch else 100.0
                return score, role_entry.title

    # 3. Compound token-rule match for composite / inverted cloud & infrastructure titles (O(N), zero backtracking)
    for required_patterns, canonical_role in _COMPOUND_TITLE_RULES:
        if all(pat.search(cleaned_title) for pat in required_patterns):
            score = 72.0 if has_seniority_mismatch else 85.0
            return score, canonical_role

    return 0.0, ""


def extract_keywords(text: str) -> List[str]:
    """
    Extracts normalized technical keywords from arbitrary job description text.
    Handles HTML tags, acronyms, case-insensitivity, and deduplication.

    Guarantees:
    - Empty input returns empty list [].
    - Robust against noise, HTML, and long repetitive strings.
    - Preserves canonical presentation format.
    """
    if not text or not text.strip():
        return []

    cleaned_text = clean_html(text)
    if not cleaned_text.strip():
        return []

    lower_text = cleaned_text.lower()

    # Sort terms by length descending to match longer phrases first (e.g. "azure app service" before "azure")
    sorted_terms = sorted(CANONICAL_TECH_MAP.keys(), key=len, reverse=True)

    found_keywords: List[str] = []
    seen: Set[str] = set()

    for raw_term in sorted_terms:
        canonical = CANONICAL_TECH_MAP[raw_term]
        if canonical in seen:
            continue
        if raw_term not in lower_text:
            continue
        pattern = _get_boundary_regex(raw_term)
        if pattern.search(lower_text):
            seen.add(canonical)
            found_keywords.append(canonical)

    # Context-safe capitalized "Go" language detection (avoids matching English verb "go")
    if "Golang" not in seen and _SAFE_GO_LANG_RE.search(cleaned_text):
        seen.add("Golang")
        found_keywords.append("Golang")

    # Standalone "Vault" detection without colliding with "Azure Key Vault"
    if "HashiCorp Vault" not in seen and _STANDALONE_VAULT_RE.search(lower_text):
        seen.add("HashiCorp Vault")
        found_keywords.append("HashiCorp Vault")

    return found_keywords


def extract_certifications(text: str) -> List[str]:
    """Extracts certified credentials mentioned in the job description."""
    if not text or not text.strip():
        return []

    cleaned_text = clean_html(text)
    if not cleaned_text.strip():
        return []

    lower_text = cleaned_text.lower()

    certs: List[str] = []
    seen: Set[str] = set()

    for pattern_key, canonical_cert in CERT_SYNONYMS.items():
        if canonical_cert in seen:
            continue
        if pattern_key not in lower_text:
            continue
        pattern = _get_boundary_regex(pattern_key)
        if pattern.search(lower_text):
            seen.add(canonical_cert)
            certs.append(canonical_cert)

    return certs


extract_required_certifications = extract_certifications


def classify_target_role(text: str) -> str:
    """
    Classifies job title or description text into 1 of the 8 canonical target roles.
    Returns canonical title (e.g. 'Dev(Sec)Ops Engineer').
    """
    if not text or not text.strip():
        return "Dev(Sec)Ops Engineer"

    cleaned = clean_html(text)
    first_lines = "\n".join(cleaned.splitlines()[:5]).lower()
    full_lower = cleaned.lower()

    # 1. Check title lines first against aliases & compound token rules
    for role_entry in ROLE_ENTRIES:
        for alias in role_entry.aliases:
            if alias in first_lines and _get_boundary_regex(alias).search(first_lines):
                return role_entry.title

    first_line = next((line.strip() for line in cleaned.splitlines() if line.strip()), "")
    title_only = first_line.partition("|")[0].strip()
    compound_score, compound_role = evaluate_title_alignment(title_only)
    if compound_score > 0.0 and compound_role:
        return compound_role

    # 2. Check full text for explicit role aliases
    for role_entry in ROLE_ENTRIES:
        for alias in role_entry.aliases:
            if alias in full_lower and _get_boundary_regex(alias).search(full_lower):
                return role_entry.title

    # 3. Frequency-based scoring across role core technologies
    best_role = "Dev(Sec)Ops Engineer"
    highest_score = -1

    for role_entry in ROLE_ENTRIES:
        match_count = sum(
            1 for tech in role_entry.core_technologies
            if tech.lower() in full_lower and _get_boundary_regex(tech.lower()).search(full_lower)
        )
        if match_count > highest_score:
            highest_score = match_count
            best_role = role_entry.title

    return best_role


detect_target_role = classify_target_role
