int is_prime(int v1_n)
{
  int v0_d;
  if (!(2 > v1_n))
  {
  }
  else
    return 0;
  {
    v0_d = 2;
    while (v1_n >= (v0_d * v0_d))
    {
      if (!(0 == (v1_n % v0_d)))
      {
      }
      else
        return 0;
      v0_d++;
    }

  }
  return 1;
}


