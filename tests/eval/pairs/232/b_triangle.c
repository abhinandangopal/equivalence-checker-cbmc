int triangle(int a, int b, int c)
{
  if (!(((a <= 0) || (b <= 0)) || (c <= 0)))
  {
  }
  else
    return 0;
  if (!((((a + b) <= c) || ((a + c) <= b)) || ((b + c) <= a)))
  {
  }
  else
    return 0;
  if (!((a == b) && (b == c)))
  {
  }
  else
    return 3;
  if (!(((a == b) || (b == c)) || (a == c)))
  {
  }
  else
    return 2;
  return 1;
}


