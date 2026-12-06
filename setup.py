#!/usr/bin/env python3
"""setup.py for anyror-cli (cli-anything-anyror).

Install:  pip install -e .
Commands: anyror  (and cli-anything-anyror, the CLI-Anything naming)
"""

from setuptools import find_namespace_packages, setup

with open("README.md", encoding="utf-8") as fh:
    long_description = fh.read()

setup(
    name="anyror-gujarat-cli",
    version="0.1.0",
    author="anyror-cli contributors",
    description="Agent-native CLI for AnyRoR, Gujarat's land record portal "
                "(7/12, 8A, VF-6 entries, 135-D notices, owner search and more).",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/dakshstack/anyror-gujarat-cli",
    packages=find_namespace_packages(include=["cli_anything.*"]),
    python_requires=">=3.10",
    install_requires=[
        "click>=8.0.0",
        "requests>=2.28.0",
        "beautifulsoup4>=4.11.0",
        "prompt-toolkit>=3.0.0",
    ],
    extras_require={"dev": ["pytest>=7.0.0"]},
    entry_points={
        "console_scripts": [
            "anyror=cli_anything.anyror.anyror_cli:main",
            "cli-anything-anyror=cli_anything.anyror.anyror_cli:main",
        ],
    },
    package_data={"cli_anything.anyror": ["skills/*.md", "README.md"]},
    include_package_data=True,
    zip_safe=False,
    classifiers=[
        "Development Status :: 3 - Alpha",
        "Environment :: Console",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: Apache Software License",
        "Natural Language :: Gujarati",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Topic :: Internet :: WWW/HTTP",
    ],
)
