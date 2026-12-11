import { Cart } from './cart';

describe('Cart', () => {
  it('adds item 0', () => {
    const c = new Cart();
    c.add0('x');
    expect(c.size()).toBe(1);
  });

  it('adds item 1', () => {
    const c = new Cart();
    c.add1('x');
    expect(c.size()).toBe(1);
  });

  it('adds item 2', () => {
    const c = new Cart();
    c.add2('x');
    expect(c.size()).toBe(1);
  });

  it('adds item 3', () => {
    const c = new Cart();
    c.add3('x');
    expect(c.size()).toBe(1);
  });

  it('adds item 4', () => {
    const c = new Cart();
    c.add4('x');
    expect(c.size()).toBe(1);
  });

  it('adds item 5', () => {
    const c = new Cart();
    c.add5('x');
    expect(c.size()).toBe(1);
  });

  it('adds item 6', () => {
    const c = new Cart();
    c.add6('x');
    expect(c.size()).toBe(1);
  });

  it('adds item 7', () => {
    const c = new Cart();
    c.add7('x');
    expect(c.size()).toBe(1);
  });

  it('adds item 8', () => {
    const c = new Cart();
    c.add8('x');
    expect(c.size()).toBe(1);
  });

  it('adds item 9', () => {
    const c = new Cart();
    c.add9('x');
    expect(c.size()).toBe(1);
  });

  it('adds item 10', () => {
    const c = new Cart();
    c.add10('x');
    expect(c.size()).toBe(1);
  });

  it('adds item 11', () => {
    const c = new Cart();
    c.add11('x');
    expect(c.size()).toBe(1);
  });
});
