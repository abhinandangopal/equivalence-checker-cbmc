int triangle(int a, int b, int c)
{
  if (((0 >= a) || (0 >= b)) || (0 >= c))
    return 0;
  if (((c >= (b + a)) || (b >= (c + a))) || (a >= (c + b)))
    return 0;
  if ((b == a) && (c == b))
    return 3;
  if (((b == a) || (c == b)) || (c == a))
    return 2;
  return 1;
}


