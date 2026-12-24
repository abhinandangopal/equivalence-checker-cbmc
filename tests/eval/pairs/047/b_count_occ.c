int count_occ(int a[], int n, int x)
{
  int c = 0;
  int i;
  {
    i = 0;
    while (i < n)
    {
      if (a[i] == x)
        c++;
      i++;
    }

  }
  return c;
}


