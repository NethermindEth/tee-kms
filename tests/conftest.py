"""
PyTest fixtures for Guardian integration tests

This module provides fixtures for:
- Measurement registry service (Docker container)
- Multi-node Guardian cluster
- Test data population
"""

import pytest
import docker
import requests
import time
import json
import subprocess
from typing import List, Dict
