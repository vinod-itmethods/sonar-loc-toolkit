export class Cart {
  private items: string[] = [];

  add0(item: string): void {
    if (item.length > 0) {
      this.items.push(item + '-0');
    }
  }

  add1(item: string): void {
    if (item.length > 0) {
      this.items.push(item + '-1');
    }
  }

  add2(item: string): void {
    if (item.length > 0) {
      this.items.push(item + '-2');
    }
  }

  add3(item: string): void {
    if (item.length > 0) {
      this.items.push(item + '-3');
    }
  }

  add4(item: string): void {
    if (item.length > 0) {
      this.items.push(item + '-4');
    }
  }

  add5(item: string): void {
    if (item.length > 0) {
      this.items.push(item + '-5');
    }
  }

  add6(item: string): void {
    if (item.length > 0) {
      this.items.push(item + '-6');
    }
  }

  add7(item: string): void {
    if (item.length > 0) {
      this.items.push(item + '-7');
    }
  }

  add8(item: string): void {
    if (item.length > 0) {
      this.items.push(item + '-8');
    }
  }

  add9(item: string): void {
    if (item.length > 0) {
      this.items.push(item + '-9');
    }
  }

  add10(item: string): void {
    if (item.length > 0) {
      this.items.push(item + '-10');
    }
  }

  add11(item: string): void {
    if (item.length > 0) {
      this.items.push(item + '-11');
    }
  }

  size(): number {
    return this.items.length;
  }
}
