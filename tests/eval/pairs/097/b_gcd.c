int gcd(int a, int b)
{
  if (0 > a)
    a = -a;
  if (0 > b)
    b = -b;
  while (0 != b)
  {
    int t = a % b;
    a = b;
    b = t;
  }

  return a;
}


