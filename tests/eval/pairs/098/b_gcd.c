int gcd(int a, int b)
{
  if (!(a < 0))
  {
  }
  else
    a = -a;
  if (!(b < 0))
  {
  }
  else
    b = -b;
  while (b != 0)
  {
    int t = a % b;
    a = b;
    b = t;
  }

  return a;
}


