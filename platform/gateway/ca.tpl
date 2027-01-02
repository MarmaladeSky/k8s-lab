{
  "subject": {{ toJson .Subject }},
  "keyUsage": ["certSign", "crlSign"],
  "basicConstraints": {"isCA": true, "maxPathLen": 0},
  "nameConstraints": {
    "critical": true,
    "permittedDNSDomains": ["lab.test"],
    "excludedDNSDomains": ["git.lab.test", "ci.lab.test", "secrets.lab.test"],
    "excludedIPRanges": ["0.0.0.0/0", "::/0"]
  }
}
