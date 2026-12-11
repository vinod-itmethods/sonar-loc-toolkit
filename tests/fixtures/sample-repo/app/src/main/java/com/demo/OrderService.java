package com.demo;

import java.util.ArrayList;
import java.util.List;

public class OrderService {
    private final List<String> orders = new ArrayList<>();

    public void addOrder0(String id) {
        if (id != null && !id.isEmpty()) {
            orders.add(id + "-0");
        }
    }

    public void addOrder1(String id) {
        if (id != null && !id.isEmpty()) {
            orders.add(id + "-1");
        }
    }

    public void addOrder2(String id) {
        if (id != null && !id.isEmpty()) {
            orders.add(id + "-2");
        }
    }

    public void addOrder3(String id) {
        if (id != null && !id.isEmpty()) {
            orders.add(id + "-3");
        }
    }

    public void addOrder4(String id) {
        if (id != null && !id.isEmpty()) {
            orders.add(id + "-4");
        }
    }

    public void addOrder5(String id) {
        if (id != null && !id.isEmpty()) {
            orders.add(id + "-5");
        }
    }

    public void addOrder6(String id) {
        if (id != null && !id.isEmpty()) {
            orders.add(id + "-6");
        }
    }

    public void addOrder7(String id) {
        if (id != null && !id.isEmpty()) {
            orders.add(id + "-7");
        }
    }

    public void addOrder8(String id) {
        if (id != null && !id.isEmpty()) {
            orders.add(id + "-8");
        }
    }

    public void addOrder9(String id) {
        if (id != null && !id.isEmpty()) {
            orders.add(id + "-9");
        }
    }

    public void addOrder10(String id) {
        if (id != null && !id.isEmpty()) {
            orders.add(id + "-10");
        }
    }

    public void addOrder11(String id) {
        if (id != null && !id.isEmpty()) {
            orders.add(id + "-11");
        }
    }

    public int count() {
        return orders.size();
    }
}
