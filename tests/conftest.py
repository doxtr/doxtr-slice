"""Shared test fixtures for ``doxtr-slice`` unit and Sphinx build tests."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

# Minimal valid 1x1 PNG bytes.
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


@pytest.fixture()
def kb_project(tmp_path: Path) -> Path:
    """Create a rich multi-part Sphinx KB project with images, dark variants, CSV tables, footnotes, and xlinks."""
    proj = tmp_path / "kb"
    src = proj / "source"
    (src / "software-dev" / "img").mkdir(parents=True)
    (src / "networking" / "routing" / "img").mkdir(parents=True)
    (src / "networking" / "data").mkdir(parents=True)
    (src / "_static").mkdir(parents=True)
    (src / "_templates").mkdir(parents=True)
    (src / "xlinks").mkdir(parents=True)

    # Write PNG assets + dark companions
    (src / "software-dev" / "img" / "prog.png").write_bytes(_PNG_1X1)
    (src / "software-dev" / "img" / "prog_dark.png").write_bytes(_PNG_1X1)
    (src / "networking" / "routing" / "img" / "mpls.png").write_bytes(_PNG_1X1)
    (src / "networking" / "img_tcp.png").write_bytes(_PNG_1X1)
    (src / "networking" / "img_osi_excluded.png").write_bytes(_PNG_1X1)
    (src / "_static" / "custom.css").write_text("body { color: #222; }\n", encoding="utf-8")
    (src / "_templates" / "extra.html").write_text("<!-- extra -->\n", encoding="utf-8")

    # Write CSV data & snippet include
    (src / "networking" / "data" / "ports.csv").write_text(
        "Protocol,Port\nTCP,80\nUDP,53\n",
        encoding="utf-8",
    )
    (src / "networking" / "data" / "sample.py").write_text(
        "def send_udp():\n    return True\n",
        encoding="utf-8",
    )
    (src / "xlinks" / "links.xlink").write_text(
        "rfc791 :: RFC 791 :: https://datatracker.ietf.org/doc/html/rfc791 :: networking\n",
        encoding="utf-8",
    )

    (src / "conf.py").write_text(
        """
project = "IT Knowledge Base"
author = "KB Author"
version = "2.0"
release = "2.0"
extensions = ["doxtr_xlink", "doxtr_slice"]
html_theme = "alabaster"
html_static_path = ["_static"]
templates_path = ["_templates"]
xlink_directory = "xlinks"
numfig = True
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (src / "index.rst").write_text(
        """
#################
IT Knowledge Base
#################

Welcome to the complete IT knowledge base.

.. toctree::
   :maxdepth: 4

   software-dev/index
   networking/index
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (src / "software-dev" / "index.rst").write_text(
        """
********************
Software Development
********************

Overview of software engineering practices.

.. toctree::
   :maxdepth: 3

   intro-programming
   advanced-compilers
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (src / "software-dev" / "intro-programming.rst").write_text(
        """
.. _intro-prog:

===========================
Introduction to Programming
===========================

.. |lang| replace:: Python

This document teaches programming fundamentals using |lang|.

Variables and Types
-------------------

Variables bind names to typed values.

.. figure:: ./img/prog.png
   :alt: Prog Diagram

   Programming flow diagram.

Internal Notes
--------------

Secret draft notes that should be excludable.
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (src / "software-dev" / "advanced-compilers.rst").write_text(
        """
.. _adv-compilers:

==================
Advanced Compilers
==================

Compilers transform source code into machine code. See :ref:`intro-prog`.
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (src / "networking" / "index.rst").write_text(
        """
**********
Networking
**********

Comprehensive networking handbook.

.. toctree::
   :maxdepth: 3

   intro-networking
   routing/index
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (src / "networking" / "intro-networking.rst").write_text(
        """
.. _intro-net:

==========================
Introduction to Networking
==========================

.. |netproto| replace:: IPv4

This chapter introduces computer networks running |netproto|.

.. code-block:: rst

   Fake Heading Inside Code
   ========================

OSI Model
---------

.. _osi-model:

The OSI model defines seven layers. Look at the diagram below.

.. image:: ./img_osi_excluded.png
   :alt: Excluded OSI Diagram

See also :doc:`/software-dev/advanced-compilers` and :ref:`bgp-guide` and |xlink-ref-osi-model| and :numref:`fig-osi`.

.. _fig-osi:

.. figure:: ./img_osi_excluded.png
   :alt: OSI Fig

   OSI Figure Caption

Transport Layer
---------------

Overview of transport protocols.

TCP
^^^

.. _tcp-sec:

TCP provides reliable ordered streams [1]_. Compare with `OSI Model`_ or :ref:`bgp-guide`.

.. figure:: ./img_tcp.png
   :alt: TCP Diagram

   TCP handshake diagram.

.. csv-table:: Common Ports
   :header-rows: 1
   :file: data/ports.csv

UDP
^^^

.. _udp-sec:

UDP provides datagrams. See :download:`sample code <data/sample.py>`.

.. [1] RFC 793 defines TCP.
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (src / "networking" / "routing" / "index.rst").write_text(
        """
Routing
=======

Routing protocols and packet forwarding.

.. toctree::
   :maxdepth: 2

   intro-mpls
   bgp
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (src / "networking" / "routing" / "intro-mpls.rst").write_text(
        """
.. _intro-mpls:

====================
Introduction to MPLS
====================

MPLS forwards packets using labels. Reference to excluded :ref:`bgp-guide` and |xlink-ref-bgp-deep-dive| and :ref:`tcp-sec`.

.. image:: ./img/mpls.png
   :alt: MPLS Labels
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (src / "networking" / "routing" / "bgp.rst").write_text(
        """
.. _bgp-guide:

===
BGP
===

Border Gateway Protocol exchanges routing tables across AS boundaries.

BGP Deep Dive
-------------

Detailed BGP path selection attributes.
""".strip()
        + "\n",
        encoding="utf-8",
    )

    return proj


@pytest.fixture()
def myst_project(tmp_path: Path) -> Path:
    """Create a MyST Markdown Sphinx KB fixture."""
    proj = tmp_path / "myst_kb"
    src = proj / "source"
    (src / "img").mkdir(parents=True)
    (src / "img" / "arch.png").write_bytes(_PNG_1X1)
    (src / "img" / "excluded.png").write_bytes(_PNG_1X1)

    (src / "conf.py").write_text(
        """
project = "MyST KB"
extensions = ["myst_parser"]
html_theme = "alabaster"
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (src / "index.md").write_text(
        """
# MyST KB

Welcome to MyST KB.

```{toctree}
:maxdepth: 2

topic
excluded
```
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (src / "topic.md").write_text(
        """
# Networking Topic

Intro paragraph in MyST.

```markdown
# Not a real heading
```

(kept-sec)=
## Kept Section

Kept content with image ![Arch](img/arch.png) and footnote [^f1]. Also see {ref}`hidden-sec`.

## Dropped Section

Dropped content with ![Excl](img/excluded.png).

[^f1]: Rescued MyST footnote.
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (src / "excluded.md").write_text(
        """
(hidden-sec)=
# Excluded Doc

This whole doc is excluded unless auto-included.
""".strip()
        + "\n",
        encoding="utf-8",
    )
    return proj
