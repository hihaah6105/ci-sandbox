# SPDX-License-Identifier: Apache-2.0
"""Counts the deliverable files written so far."""
import common

common.result(len(common.deliverables(common.arguments())))
