# -*- coding: utf-8 -*-
# Copyright (c) 2021-2026, libracore AG and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
import telnetlib
from frappe.utils import cint, get_datetime
from random import randrange 
import requests
from requests.auth import HTTPDigestAuth
from frappe.utils.password import get_decrypted_password

# only consider weight above this threshold as positive displacement
ZERO_WEIGHT_OFFSET = 250

class TruckScale(Document):
    pass


@frappe.whitelist(allow_guest=True)
def get_weight(truck_scale, validated=False, debug=False):
    try:
        scale = frappe.get_doc("Truck Scale", truck_scale)              # read settings
        if cint(scale.random_mode) == 1:
            return {'weight': randrange(1000, 40000), 'process_id': "RANDOM"}
        connection = telnetlib.Telnet(scale.host, scale.port, timeout=10)   # connect
        lines = None
        if scale.scale_type == "Pfister":
            if cint(scale.validated == 1) or validated:
                connection.write(b"MP\r\n")                             # send get weight with process number command
                response = connection.read_until(b'kg')                 # read response
                lines = response.decode('ascii').split("\r\n")          # separate lines
                if debug:
                    print("{0}".format(response.decode('ascii')))
                parts = lines[-1].split(" ")                            # parse response (something like "$MP0000021       1234kg"
                process_id = parts[0]
                weight = float(parts[-1].split("kg")[0])                # from last segment, split by kg and take first group
            else:
                # insecure non-validated weighing
                connection.write(b"XB\r\n")                             # send get weight command
                response = connection.read_some()                       # read response
                parts = response.decode('ascii').split("kg")            # parse response (something like 1234 kg B)
                weight = float(parts[0])
                process_id = None
        connection.close()                                              # close connection
    except Exception as err:
        weight = -1
        frappe.log_error( "{0}: {1}".format(err, lines[-1] if lines else "[no output]"), "Get weight failed")
    return {'weight': weight, 'process_id': process_id}

@frappe.whitelist()
def trace_weight(truck_scale):
    """
    Record the current weight to the Truck Scale Trace (and limit number of trace data points)
    
    Can be executed from
      $ bench execute heimbohrtechnik.mudex.doctype.truck_scale.truck_scale.trace_weight --kwargs "{'truck_scale': 'MudEx'}"
    or (using access token/credentials)
      /api/method/heimbohrtechnik.mudex.doctype.truck_scale.truck_scale.trace_weight?truck_scale=MudEx
      
    """
    if not frappe.db.exists("Truck Scale", truck_scale):
        return
    weight = get_weight(truck_scale)
    
    # create record
    trace = frappe.new_doc("Truck Scale Trace")
    trace.timestamp = get_datetime()
    trace.truck_scale = truck_scale
    trace.weight = weight.get('weight') or 0
    trace.insert()
    frappe.db.commit()
    
    # data point optimisation: if there is no change in last 3 point, clear out middle point
    last_3_datapoints = frappe.db.sql("""
        SELECT `name`, `weight`
        FROM `tabTruck Scale Trace`
        WHERE 
            `truck_scale` = %(truck_scale)s
        ORDER BY `creation` DESC
        LIMIT 3; """,
        {
            'truck_scale': truck_scale
        },
        as_dict=True
    )
    if len(last_3_datapoints) == 3 and \
        last_3_datapoints[0]['weight'] == last_3_datapoints[1]['weight'] and \
        last_3_datapoints[1]['weight'] == last_3_datapoints[2]['weight']:
        frappe.db.sql("""
            DELETE FROM `tabTruck Scale Trace` WHERE `name` = %(name)s;
            """,
            {
                'name': last_3_datapoints[1]['name']
            }
        )
    elif len(last_3_datapoints) == 3 and \
        last_3_datapoints[0]['weight'] > last_3_datapoints[1]['weight'] and \
        last_3_datapoints[0]['weight'] > ZERO_WEIGHT_OFFSET:
        positive_weight_detected()
    
    # clear out old records
    frappe.db.sql("""
        DELETE FROM `tabTruck Scale Trace`
        WHERE `timestamp` < DATE_SUB(NOW(), INTERVAL 96 HOUR);"""
    )
    frappe.db.commit()
    
    return


def positive_weight_detected(truck_scale):
    # trigger red signal
    switch_red_on(truck_scale)
    return

@frappe.whitelist()
def switch_red_on(truck_scale):
    scale = frappe.get_doc("Truck Scale", truck_scale)
    password = get_decrypted_password("Truck Scale", truck_scale, "signal_password", False)
    # reset green
    
    # switch on red (permanent)
    response = requests.get(
        "http://{ip}/rpc/Switch.Set".format(ip=scale.signal_ip),
        params={'id': scale.signal_red_id, 'on': "true"},
        auth=HTTPDigestAuth(scale.signal_user, password),
        timeout=5
    )
    
    if response.status_code != 200:
        frappe.log_error(title="Switch signal error", message="Got status {0} with {1}".format(response.status_code, response.text))
        
    return


@frappe.whitelist()
def switch_green_on(truck_scale):
    scale = frappe.get_doc("Truck Scale", truck_scale)
    password = get_decrypted_password("Truck Scale", truck_scale, "signal_password", False)
    
    # switch off red
    
    # switch on green for 3 minutes
    response = requests.get(
        "http://{ip}/rpc/Switch.Set".format(ip=scale.signal_ip),
        params={'id': scale.signal_green_id, 'on': "true"},
        auth=HTTPDigestAuth(scale.signal_user, password),
        timeout=5
    )
    
    if response.status_code != 200:
        frappe.log_error(title="Switch signal error", message="Got status {0} with {1}".format(response.status_code, response.text))
        
    return

@frappe.whitelist()
def reset_signal(truck_scale):
    scale = frappe.get_doc("Truck Scale", truck_scale)
    password = get_decrypted_password("Truck Scale", truck_scale, "signal_password", False)
    
    # switch off red and green
    response1 = requests.get(
        "http://{ip}/rpc/Switch.Set".format(ip=scale.signal_ip),
        params={'id': scale.signal_red_id, 'on': "false"},
        auth=HTTPDigestAuth(scale.signal_user, password),
        timeout=5
    )
    response2 = requests.get(
        "http://{ip}/rpc/Switch.Set".format(ip=scale.signal_ip),
        params={'id': scale.signal_green_id, 'on': "false"},
        auth=HTTPDigestAuth(scale.signal_user, password),
        timeout=5
    )
    
    if response1.status_code != 200 or response2.status_code != 200:
        frappe.log_error(title="Switch signal error", message="Got status {0}/{1} with {2}/{3}".format(response1.status_code, response2.status_code, response1.text, response2.text))
    else:
        switch_red_on(truck_scale)
    
    return
