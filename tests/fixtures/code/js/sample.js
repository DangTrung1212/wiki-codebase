class OrderService {
  constructor() {
    this.orders = [];
  }

  createOrder(items) {
    const order = { id: Date.now(), items };
    this.orders.push(order);
    return order;
  }
}

function calculateTotal(items) {
  return items.reduce((sum, item) => sum + item.price, 0);
}

const applyDiscount = (total, percent) => {
  return total * (1 - percent / 100);
};

module.exports = {
  OrderService,
  calculateTotal,
  applyDiscount,
};
